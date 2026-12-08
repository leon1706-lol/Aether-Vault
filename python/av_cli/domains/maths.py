"""Mathematics research helpers (V1.8.0): inventory and diff Lean 4 projects (declarations,
`sorry`s, custom axioms, `lake build` status) and check symbolic equivalence with SymPy. Both
also run as `av eval` adapters (JSON on stdin, JSON on stdout)."""
from __future__ import annotations

import math
import re
import shutil
import subprocess
import threading
from pathlib import Path

from ..sci.formats import MissingExtra, SciError

SKIP_DIRS = {".lake", "lake-packages", "build", ".git", "node_modules", ".av"}
_DECL = re.compile(r"^[ \t]*(?:@\[[^\]]*\][ \t]*)*(?:(?:private|protected|noncomputable|partial|unsafe|nonrec)[ \t]+)*"
                   r"(theorem|lemma|def|axiom|abbrev|instance|structure|inductive|class)[ \t]+([^\s:({\[]*)", re.M)


# --- Lean ---------------------------------------------------------------------------------------

def strip_lean_comments(text: str) -> str:
    """Source with `--` line comments and (nested) `/- -/` block comments blanked; string literals
    are kept intact so a `sorry` inside a docstring-like string does not count as a comment edge case."""
    out, i, n = [], 0, len(text)
    while i < n:
        two = text[i:i + 2]
        if two == "/-":
            depth, i = 1, i + 2
            while i < n and depth:
                if text[i:i + 2] == "/-":
                    depth, i = depth + 1, i + 2
                elif text[i:i + 2] == "-/":
                    depth, i = depth - 1, i + 2
                else:
                    out.append("\n" if text[i] == "\n" else " ")
                    i += 1
        elif two == "--":
            while i < n and text[i] != "\n":
                i += 1
        elif text[i] == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def _blank_strings(text: str) -> str:
    return re.sub(r'"(?:\\.|[^"\\])*"', lambda m: '"' + " " * (len(m.group(0)) - 2) + '"', text)


def lean_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.lean") if not (set(p.relative_to(root).parts[:-1]) & SKIP_DIRS))


def inventory_text(text: str) -> list[dict]:
    """Declarations of one Lean source: kind, name, statement (up to `:=`), and whether the body has
    a `sorry`/`admit`."""
    code = strip_lean_comments(text)
    scan = _blank_strings(code)
    matches = list(_DECL.finditer(scan))
    decls = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(code)
        chunk = code[match.start():end]
        header = re.split(r":=|\bwhere\b|\n\s*\|", chunk, maxsplit=1)[0]
        statement = " ".join(header[match.end() - match.start():].split())
        body = _blank_strings(chunk)
        decls.append({"kind": match.group(1), "name": match.group(2) or "<anonymous>", "statement": statement,
                      "sorry": len(re.findall(r"\b(?:sorry|admit)\b", body))})
    return decls


def inventory(root: Path) -> dict:
    files = []
    for path in lean_files(root):
        text = path.read_text(encoding="utf-8", errors="replace")
        files.append({"file": str(path.relative_to(root)).replace("\\", "/"), "declarations": inventory_text(text)})
    return _totals({"root": str(root), "files": files})


def _totals(inv: dict) -> dict:
    decls = [d for f in inv["files"] for d in f["declarations"]]
    proofs = [d for d in decls if d["kind"] in ("theorem", "lemma")]
    inv["totals"] = {"files": len(inv["files"]), "declarations": len(decls),
                     "theorems": len(proofs), "defs": sum(d["kind"] in ("def", "abbrev", "instance") for d in decls),
                     "axioms": sum(d["kind"] == "axiom" for d in decls),
                     "sorry": sum(d["sorry"] for d in decls), "theorems_with_sorry": sum(1 for d in proofs if d["sorry"])}
    inv["axioms"] = [{"file": f["file"], "name": d["name"]} for f in inv["files"] for d in f["declarations"] if d["kind"] == "axiom"]
    return inv


def _flat(inv: dict) -> dict[str, dict]:
    return {f"{f['file']}::{d['name']}": d for f in inv["files"] for d in f["declarations"]}


def diff_inventories(old: dict, new: dict) -> dict:
    a, b = _flat(old), _flat(new)
    changed = [{"name": k, "before": a[k]["statement"], "after": b[k]["statement"]}
               for k in sorted(a.keys() & b.keys()) if a[k]["statement"] != b[k]["statement"] or a[k]["kind"] != b[k]["kind"]]
    return {"added": sorted(b.keys() - a.keys()), "removed": sorted(a.keys() - b.keys()), "changed": changed,
            "newly_sorry": sorted(k for k in a.keys() & b.keys() if b[k]["sorry"] and not a[k]["sorry"]),
            "sorry_resolved": sorted(k for k in a.keys() & b.keys() if a[k]["sorry"] and not b[k]["sorry"]),
            "sorry_before": old["totals"]["sorry"], "sorry_after": new["totals"]["sorry"]}


def lean_build(root: Path, *, timeout: int, required: bool) -> dict:
    """`lake build` when the project has a lakefile, else `lean` per file; 'unavailable' (not a
    failure) when no toolchain is installed, unless `required`."""
    lake, lean = shutil.which("lake"), shutil.which("lean")
    has_lakefile = (root / "lakefile.lean").is_file() or (root / "lakefile.toml").is_file()
    if has_lakefile and lake:
        commands = [[lake, "build"]]
    elif lean and lean_files(root):
        commands = [[lean, str(p)] for p in lean_files(root)]
    else:
        if required:
            raise SciError("no Lean toolchain found: install elan (https://github.com/leanprover/elan) so `lake` is on PATH")
        return {"status": "unavailable", "detail": "lake/lean not on PATH" if not (lake or lean) else "no lakefile.lean/.toml and no lean binary"}
    errors = warnings = 0
    tail = ""
    for command in commands:
        try:
            proc = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"status": "timeout", "detail": f"{' '.join(command[:2])} exceeded {timeout}s"}
        except OSError as error:
            return {"status": "unavailable", "detail": str(error)}
        output = proc.stdout + proc.stderr
        errors += len(re.findall(r"\berror\b", output)) if proc.returncode else 0
        warnings += len(re.findall(r"declaration uses '?sorry'?", output))
        tail = output[-1500:]
        if proc.returncode:
            return {"status": "failed", "exit_code": proc.returncode, "errors": max(errors, 1), "sorry_warnings": warnings, "tail": tail}
    return {"status": "ok", "errors": 0, "sorry_warnings": warnings, "tail": tail}


def lean_score(inv: dict, build: dict) -> float:
    """Adapter score: the fraction of theorems proved (no sorry), 0.0 if the build fails."""
    if build["status"] in ("failed", "timeout"):
        return 0.0
    theorems = inv["totals"]["theorems"]
    return 1.0 if not theorems else (theorems - inv["totals"]["theorems_with_sorry"]) / theorems


# --- SymPy ---------------------------------------------------------------------------------------

_FUNCS = ("sin cos tan cot sec csc asin acos atan sinh cosh tanh asinh acosh atanh exp log ln sqrt cbrt Abs abs sign floor "
          "ceiling factorial gamma erf min max Min Max binomial atan2 re im conjugate").split()
_ALIASES = {"ln": "log", "min": "Min", "max": "Max", "abs": "Abs"}
_CONSTANTS = {"pi": "pi", "E": "E", "I": "I", "oo": "oo", "e": "E"}
_ALLOWED_CHARS = re.compile(r"^[A-Za-z0-9_+\-*/^().,\s]*$")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _sympy():
    try:
        import sympy
    except ImportError:
        raise MissingExtra("sympy", "math", "symbolic checks") from None
    return sympy


def parse_expression(text: str, assume: str | None, declared: list[str]):
    """SymPy parses with `eval`, so untrusted text (model output) is checked first: a character
    whitelist, no dunder names, every identifier either a whitelisted function/constant or a plain
    symbol, and an eval namespace with no builtins and no other sympy objects."""
    sp = _sympy()
    from sympy.parsing.sympy_parser import convert_xor, implicit_multiplication_application, parse_expr, standard_transformations

    if not isinstance(text, str) or not text.strip():
        raise SciError("an expression is required")
    if len(text) > 2000:
        raise SciError("expression is longer than 2000 characters")
    if not _ALLOWED_CHARS.match(text) or "__" in text:
        raise SciError(f"expression has characters outside letters, digits and + - * / ^ ( ) . , : {text[:60]!r}")
    if re.search(r"(?:factorial|gamma|binomial)", text) and re.search(r"\d{4,}|\d\s*(?:\*\*|\^)|(?:\*\*|\^)\s*\d", text):
        # These evaluate eagerly even in an unevaluated parse, so large numeric arguments are refused up front.
        raise SciError("factorial/gamma/binomial with large or computed numeric arguments are refused")
    if re.search(r"\b(?:factorial|gamma|binomial)\b", text) and re.search(r"\d{4,}|\d\s*(?:\*\*|\^)|(?:\*\*|\^)\s*\d", text):
        # These evaluate eagerly even in an unevaluated parse, so large numeric arguments are refused up front.
        raise SciError("factorial/gamma/binomial with large or computed numeric arguments are refused")
    kwargs = {assume: True} if assume else {}
    names: dict = {}
    for name in _NAME.findall(text):
        if name in declared:
            names[name] = sp.Symbol(name, **kwargs)
        elif name in _FUNCS:
            names[name] = getattr(sp, _ALIASES.get(name, name))
        elif name in _CONSTANTS:
            names[name] = getattr(sp, _CONSTANTS[name])
        elif len(name) > 24:
            raise SciError(f"symbol name '{name[:30]}' is too long")
        else:
            names[name] = sp.Symbol(name, **kwargs)
    for name in declared:
        names.setdefault(name, sp.Symbol(name, **kwargs))
    scope = {name: getattr(sp, name) for name in ("Integer", "Float", "Rational", "Symbol", "Add", "Mul", "Pow", "Mod", "Tuple")}
    scope["__builtins__"] = {}
    transformations = standard_transformations + (convert_xor, implicit_multiplication_application)
    try:
        # Parsed unevaluated so nothing is computed before `_guard_size` has looked at it.
        expr = parse_expr(text, local_dict=names, global_dict=scope, transformations=transformations, evaluate=False)
    except Exception as error:  # SyntaxError, TypeError (calling a symbol), sympy's own parse errors
        raise SciError(f"cannot parse '{text[:80]}': {type(error).__name__}") from None
    _guard_size(sp, expr, text)
    try:
        return expr.doit()
    except Exception as error:
        raise SciError(f"cannot evaluate '{text[:80]}': {type(error).__name__}") from None


_BIG_ARG = ("factorial", "binomial", "gamma")


def _guard_size(sp, expr, text: str) -> None:
    """Refuse expressions whose evaluation could run away (9**9**9**9, factorial(10**9)): every
    purely numeric power needs |exponent| <= 1000 and numeric factorial/gamma/binomial arguments
    <= 1000. The magnitudes are estimated with mpmath floats, which cannot themselves blow up."""
    if sp.count_ops(expr) > 2000:
        raise SciError("expression is too large (more than 2000 operations)")
    for power in expr.atoms(sp.Pow):
        if not power.free_symbols and abs(sp.N(power.exp)) > 1000:
            raise SciError(f"refusing a numeric power with exponent beyond 1000 in '{text[:60]}'")
    for call in expr.atoms(sp.Function):
        if call.func.__name__ in _BIG_ARG and not call.free_symbols and any(abs(sp.N(a)) > 1000 for a in call.args):
            raise SciError(f"refusing {call.func.__name__} of a number beyond 1000 in '{text[:60]}'")


def _with_timeout(func, seconds: float):
    """Run `func()` in a daemon thread; (done, value). A hung simplify cannot be killed, but as a
    daemon thread it never blocks interpreter exit."""
    box: dict = {}

    def target():
        try:
            box["value"] = func()
        except Exception as error:
            box["error"] = error

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        return False, None
    if "error" in box:
        raise box["error"]
    return True, box["value"]


def equivalent(a_text: str, b_text: str, *, symbols: list[str] | None = None, assume: str | None = None,
               samples: int = 20, timeout: float = 10.0) -> dict:
    """{'equivalent': True|False|None, 'method', ...}. True only when `simplify(a-b)` is exactly 0;
    False only on a numeric counterexample; otherwise None (unknown) with numeric agreement noted."""
    sp = _sympy()
    a, b = parse_expression(a_text, assume, symbols or []), parse_expression(b_text, assume, symbols or [])
    difference = a - b
    free = sorted(a.free_symbols | b.free_symbols, key=lambda s: s.name)   # the sides, not the difference: x vs x+1 differs by the constant -1
    done, simplified = _with_timeout(lambda: sp.simplify(difference), timeout)
    if done and simplified == 0:
        return {"equivalent": True, "method": "simplify", "symbols": [s.name for s in free]}
    import random

    rng, tested, worst = random.Random(0), 0, 0.0
    for _ in range(max(samples, 0)):
        point = {s: sp.Rational(rng.randint(5, 40), 10) for s in free}   # 0.5 .. 4.0, exact so no float noise in the inputs
        try:
            value = complex(sp.N(difference.subs(point), 30))
            reference = complex(sp.N(a.subs(point), 30))
        except (TypeError, ValueError, ZeroDivisionError):
            continue
        if any(math.isnan(x) or math.isinf(x) for x in (value.real, value.imag)):
            continue
        tested += 1
        scale = 1.0 + abs(reference)
        worst = max(worst, abs(value) / scale)
        if abs(value) / scale > 1e-9:
            return {"equivalent": False, "method": "numeric-counterexample", "symbols": [s.name for s in free],
                    "counterexample": {s.name: float(v) for s, v in point.items()}, "difference": abs(value)}
    if tested == 0 and not done:
        return {"equivalent": None, "method": "timeout", "symbols": [s.name for s in free]}
    return {"equivalent": None, "method": "numeric-agreement" if tested else "timeout", "symbols": [s.name for s in free],
            "samples_agreeing": tested, "simplify_finished": done}
