import Mathlib.Data.List.Basic
import AetherVaultFormal.IgnoreRules

/-!
# `revparse`: `BASE`, `BASE~N`, `BASE^`, `BASE^N`

`walk` applies steps over a parent function. `~N` goes N first-parents back, `^N` takes the Nth parent (`^0` is the
commit itself); a step off the history gives `none`.
-/

namespace AetherVaultFormal.RevParse

variable (parents : Nat → List Nat)

/-- A step: `(true, n)` is `~n`, `(false, n)` is `^n`. -/
abbrev Step := Bool × Nat

def back : Nat → Nat → Option Nat
  | 0, c => some c
  | k + 1, c => match parents c with
    | [] => none
    | p :: _ => back k p

def stepOp (c : Nat) : Step → Option Nat
  | (true, n) => back parents n c
  | (false, n) => if n = 0 then some c else (parents c)[n - 1]?

def walk (start : Nat) (ops : List Step) : Option Nat :=
  ops.foldl (fun acc op => acc.bind fun c => stepOp parents c op) (some start)

theorem tilde_zero_identity (s : Nat) : walk parents s [(true, 0)] = some s := rfl

theorem caret_zero_identity (s : Nat) : walk parents s [(false, 0)] = some s := rfl

theorem back_add (a b : Nat) : ∀ c, back parents (a + b) c = (back parents a c).bind (back parents b) := by
  induction a with
  | zero => intro c; simp [back]
  | succ a ih =>
    intro c
    have : a + 1 + b = (a + b) + 1 := by omega
    rw [this]
    cases hp : parents c with
    | nil => simp [back, hp]
    | cons p ps => simp [back, hp, ih]

/-- `~a~b = ~(a+b)`. -/
theorem tilde_add (s a b : Nat) : walk parents s [(true, a), (true, b)] = walk parents s [(true, a + b)] := by
  simp [walk, stepOp, back_add]

/-- `^` is `~1`. -/
theorem caret_eq_tilde_one (c : Nat) : stepOp parents c (false, 1) = stepOp parents c (true, 1) := by
  cases hp : parents c <;> simp [stepOp, back, hp]

theorem walk_append (s : Nat) (o1 o2 : List Step) :
    walk parents s (o1 ++ o2) = (walk parents s o1).bind fun c => walk parents c o2 := by
  unfold walk
  rw [List.foldl_append]
  cases ho : o1.foldl (fun acc op => acc.bind fun c => stepOp parents c op) (some s) with
  | none =>
    simp only [Option.bind_none]
    induction o2 with
    | nil => rfl
    | cons x xs ih => simpa using ih
  | some c => rfl

theorem off_the_history_is_none (c : Nat) (h : parents c = []) : walk parents c [(true, 1)] = none := by
  simp [walk, stepOp, back, h]

theorem second_parent_missing (c : Nat) (p : Nat) (h : parents c = [p]) : walk parents c [(false, 2)] = none := by
  simp [walk, stepOp, h]

theorem caret_picks_the_nth_parent (c p q : Nat) (h : parents c = [p, q]) : walk parents c [(false, 2)] = some q := by
  simp [walk, stepOp, h]

def isDigit (c : Char) : Bool := '0' ≤ c && c ≤ '9'

def digitsToNat (l : List Char) : Nat := l.foldl (fun acc c => acc * 10 + (c.toNat - 48)) 0

/-- The `([~^])(\d*)` steps; anything else is an error. -/
def parseOps : Nat → List Char → Option (List Step)
  | 0, l => if l.isEmpty then some [] else none
  | _ + 1, [] => some []
  | f + 1, c :: rest =>
    if c = '~' ∨ c = '^' then
      let ds := rest.takeWhile isDigit
      let rest' := rest.dropWhile isDigit
      let n := if ds.isEmpty then 1 else digitsToNat ds
      (parseOps f rest').map fun ops => (decide (c = '~'), n) :: ops
    else none

/-- `parse_rev`: the base up to the first `~`/`^` and its steps. -/
def parseRev (s : List Char) : Option (List Char × List Step) :=
  let r := IgnoreRules.trim s
  let base := r.takeWhile (fun c => c ≠ '~' ∧ c ≠ '^')
  let tail := r.dropWhile (fun c => c ≠ '~' ∧ c ≠ '^')
  if base.isEmpty then none else (parseOps (tail.length + 1) tail).map fun ops => (base, ops)

theorem empty_base_rejected : parseRev ['~', '1'] = none := by decide
theorem stray_text_rejected : parseRev ['a', '~', '1', 'x'] = none := by decide
theorem tilde_defaults_to_one : parseRev ['a', '~'] = some (['a'], [(true, 1)]) := by decide
theorem caret_two : parseRev ['a', '^', '2'] = some (['a'], [(false, 2)]) := by decide
theorem chained : parseRev ['m', '~', '2', '^'] = some (['m'], [(true, 2), (false, 1)]) := by decide

def isHexPrefix (l : List Char) : Bool :=
  decide (4 ≤ l.length) && decide (l.length ≤ 64) &&
    l.all fun c => let d := (IgnoreRules.lower [c]).headD ' '; ('0' ≤ d && d ≤ '9') || ('a' ≤ d && d ≤ 'f')

/-- `pick_prefix`: an exact match wins; otherwise exactly one prefix match, never a guess among several. -/
def pick (prefixText : List Char) (cands : List (List Char)) : Option (List Char) × List (List Char) :=
  if prefixText ∈ cands then (some prefixText, [prefixText])
  else
    let hits := cands.filter (prefixText.isPrefixOf ·)
    ((if hits.length = 1 then hits.head? else none), hits)

theorem ambiguous_prefix_refused (p : List Char) (cands : List (List Char)) (hn : p ∉ cands)
    (h : 2 ≤ (cands.filter (p.isPrefixOf ·)).length) : (pick p cands).1 = none := by
  simp [pick, hn]
  intro h1
  omega

theorem exact_match_wins (p : List Char) (cands : List (List Char)) (h : p ∈ cands) : (pick p cands).1 = some p := by
  simp [pick, h]

theorem unique_prefix_resolves (p c : List Char) (cands : List (List Char)) (hn : p ∉ cands)
    (h : cands.filter (p.isPrefixOf ·) = [c]) : (pick p cands).1 = some c := by
  simp [pick, hn, h]

end AetherVaultFormal.RevParse
