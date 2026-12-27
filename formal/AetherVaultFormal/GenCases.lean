import AetherVaultFormal.PolicyGate
import AetherVaultFormal.FreezeGate
import AetherVaultFormal.ReviewGate
import AetherVaultFormal.Budget
import AetherVaultFormal.Authorize
import AetherVaultFormal.ExitCodes
import AetherVaultFormal.StageWorkers
import AetherVaultFormal.RefNames
import AetherVaultFormal.PathSafe
import AetherVaultFormal.EnvQuoting
import AetherVaultFormal.UpdateCheck
import AetherVaultFormal.RateLimit
import AetherVaultFormal.Merge
import AetherVaultFormal.MergeBase
import AetherVaultFormal.IgnoreRules
import AetherVaultFormal.AuditChain
import AetherVaultFormal.Pointer
import AetherVaultFormal.CasObject
import AetherVaultFormal.SigningCanonical
import AetherVaultFormal.Attributes
import AetherVaultFormal.Semdiff
import AetherVaultFormal.DaemonProtocol
import AetherVaultFormal.RevParse
import AetherVaultFormal.GcMark
import AetherVaultFormal.Cdc
import AetherVaultFormal.Plans
import Mathlib.Algebra.Order.Field.Rat
import Lean.Data.Json

/-!
# Differential cases

`lake env lean --run AetherVaultFormal/GenCases.lean <out-dir>` (what `av prove --regen-cases` runs) evaluates every
model on seeded pseudo-random inputs plus fixed edge cases and writes `<out-dir>/<target>.json`;
`tests/test_formal_differential_*.py` feed the same inputs to the Python functions. A rational is
`{"num": n, "den": d}`; `av prove --regen-cases` adds each file's `spec_sha256`.
-/

open Lean

namespace AetherVaultFormal.GenCases

abbrev Gen := StateM Nat

def nextNat (bound : Nat) : Gen Nat := do
  let s ← get
  let s' := (s * 6364136223846793005 + 1442695040888963407) % 18446744073709551616
  set s'
  return (s' / 8589934592) % (max bound 1)

def randBool : Gen Bool := do return (← nextNat 2) == 1

/-- Uniform on the grid `{lo, lo + 1/den, ..., hi}`. -/
def randQ (lo hi : Int) (den : Nat := 100) : Gen ℚ := do
  let span := ((hi - lo) * den).toNat + 1
  let k ← nextNat span
  return ((lo * den + (k : Int) : Int) : ℚ) / (den : ℚ)

def pick {β : Type} [Inhabited β] (xs : List β) : Gen β := do
  return xs.getD (← nextNat xs.length) default

def qj (q : ℚ) : Json := Json.mkObj [("num", toJson q.num), ("den", toJson q.den)]
def oqj : Option ℚ → Json
  | some q => qj q
  | none => Json.null

def file (target : String) (specs : List String) (cases : List Json) : Json :=
  Json.mkObj [("target", target), ("spec_files", toJson specs), ("cases", Json.arr cases.toArray)]

/-! ### policy_gate -/

open PolicyGate in
def policyGate : Gen Json := do
  let ops : List (String × Op) := [("<", .lt), ("<=", .le), (">", .gt), (">=", .ge)]
  let mut cases : List Json := []
  for (name, op) in ops do
    for _ in [0:60] do
      let candPresent ← randBool
      let cand : Option ℚ ← if candPresent then some <$> randQ (-3) 3 10 else pure none
      let mode ← nextNat 4
      let b : Option ℚ ← randQ (-3) 3 10 >>= fun q => pure (some q)
      let baseline : Option (Option ℚ) := match mode with
        | 0 => some b
        | 1 => some none
        | _ => none
      let threshold : Option ℚ ← if mode == 3 then pure none else some <$> randQ (-3) 3 10
      cases := cases ++ [Json.mkObj [
        ("input", Json.mkObj [("op", name), ("candidate", oqj cand),
          ("baseline", match baseline with | none => Json.null | some v => Json.mkObj [("value", oqj v)]),
          ("threshold", oqj threshold)]),
        ("expected", Json.mkObj [("allowed", evaluate op cand baseline threshold)])]]
    -- the boundary: equal values
    for q in [(0 : ℚ), 1, (-1 : ℚ), (1 : ℚ) / 2] do
      cases := cases ++ [Json.mkObj [
        ("input", Json.mkObj [("op", name), ("candidate", qj q), ("baseline", Json.null), ("threshold", qj q)]),
        ("expected", Json.mkObj [("allowed", evaluate op (some q) none (some q))])]]
  return file "policy_gate" ["AetherVaultFormal/PolicyGate.lean"] cases

/-! ### freeze_gate -/

open FreezeGate in
def freezeGate : Gen Json := do
  let acts : List (String × Action) := [("promote", .promote), ("self_edit", .selfEdit), ("rollback", .rollback),
    ("read", .read), ("status", .other), ("", .other)]
  let mut cases : List Json := []
  for f in [false, true] do
    for (name, a) in acts do
      cases := cases ++ [Json.mkObj [("input", Json.mkObj [("frozen", f), ("action", name)]),
        ("expected", Json.mkObj [("blocked", frozenBlocks f a)])]]
  return file "freeze_gate" ["AetherVaultFormal/FreezeGate.lean"] cases

/-! ### review_gate -/

open ReviewGate in
def reviewGate : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:120] do
    let n ← nextNat 5
    let mut ds : List Bool := []
    for _ in [0:n] do
      ds := ds ++ [← randBool]
    let crit ← nextNat 3
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("approvals", toJson ds), ("open_critiques", crit)]),
      ("expected", Json.mkObj [("allowed", allowed ds crit)])]]
  return file "review_gate" ["AetherVaultFormal/ReviewGate.lean"] cases

/-! ### budget -/

open Budget in
def budgetCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:200] do
    let c ← randQ 0 10 2
    let s ← randQ 0 10 2
    let t ← randQ 0 10 2
    let lim (x : ℚ) : Gen (Option ℚ) := do
      let k ← nextNat 4
      if k == 0 then pure none else if k == 1 then pure (some x) else some <$> randQ 0 10 2
    let cl ← lim c
    let sl ← lim s
    let tl ← lim t
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("compute_used", qj c), ("compute_limit", oqj cl), ("storage_used", qj s),
        ("storage_limit", oqj sl), ("steps_used", qj t), ("step_limit", oqj tl)]),
      ("expected", Json.mkObj [("dims", toJson (dims c cl s sl t tl))])]]
  return file "budget" ["AetherVaultFormal/Budget.lean"] cases

def oStr : Option String → Json
  | some x => toJson x
  | none => Json.null

def oList : Option (List String) → Json
  | some l => toJson l
  | none => Json.null

/-- A random string built from `pieces`, 0 to `maxLen - 1` of them. -/
def randStr (pieces : List String) (maxLen : Nat) : Gen String := do
  let n ← nextNat maxLen
  let mut out := ""
  for _ in [0:n] do
    out := out ++ (← pick pieces)
  return out

def oPick (xs : List String) : Gen (Option (List String)) := do
  let k ← nextNat 6
  if k == 0 then return none
  if k == 1 then return some []
  let n ← nextNat 4
  let mut out : List String := []
  for _ in [0:n + 1] do
    out := out ++ [← pick xs]
  return some out

/-! ### authorize -/

open Authorize in
def authorizeCases : Gen Json := do
  let vocab := ["*", "read", "admin", "user:write", "review", "scim", "token:write", "nope"]
  let mut cases : List Json := []
  for _ in [0:120] do
    let held ← oPick vocab
    let req ← pick vocab
    cases := cases ++ [Json.mkObj [("kind", "has_scope"), ("input", Json.mkObj [("scopes", oList held), ("required", req)]),
      ("expected", Json.mkObj [("allowed", hasScope held req)])]]
  for _ in [0:120] do
    let roles ← oPick vocab
    let tok ← oPick vocab
    let r := roles.getD []
    cases := cases ++ [Json.mkObj [("kind", "effective"), ("input", Json.mkObj [("role_scopes", toJson r), ("token_scopes", oList tok)]),
      ("expected", Json.mkObj [("members", toJson (vocab.filter (effectiveMem r tok)))])]]
  for _ in [0:120] do
    let creator ← oPick vocab
    let perms ← oPick vocab
    let p := perms.getD []
    cases := cases ++ [Json.mkObj [("kind", "can_grant"), ("input", Json.mkObj [("creator", oList creator), ("permissions", toJson p)]),
      ("expected", Json.mkObj [("allowed", canGrant creator p)])]]
  for _ in [0:60] do
    let perms ← oPick (vocab ++ ["eval:write", "bogus"])
    let p := perms.getD []
    cases := cases ++ [Json.mkObj [("kind", "unknown_scopes"), ("input", Json.mkObj [("permissions", toJson p)]),
      ("expected", Json.mkObj [("unknown", toJson (unknownScopes p))])]]
  let tenants := ["t1", "t2"]
  for _ in [0:80] do
    let caller ← (do let k ← nextNat 3; if k == 0 then pure none else some <$> pick tenants)
    let proj ← (do let k ← nextNat 3; if k == 0 then pure none else some <$> pick tenants)
    let m ← pick ["GET", "get", "POST", "put", "DELETE", "patch", "HEAD"]
    let d := match projectDecision caller proj m with | .allow => "allow" | .deny => "deny" | .notFound => "not_found"
    cases := cases ++ [Json.mkObj [("kind", "project_decision"), ("input", Json.mkObj [("caller", oStr caller), ("project", oStr proj), ("method", m)]),
      ("expected", Json.mkObj [("decision", d)])]]
  for _ in [0:40] do
    let caller ← (do let k ← nextNat 3; if k == 0 then pure none else some <$> pick tenants)
    let st ← (do let k ← nextNat 4; if k == 0 then pure none else some <$> pick ["active", "suspended", "x"])
    cases := cases ++ [Json.mkObj [("kind", "tenant_decision"), ("input", Json.mkObj [("caller", oStr caller), ("status", oStr st)]),
      ("expected", Json.mkObj [("allowed", tenantAllowed caller st)])]]
  for isAdmin in [false, true] do
    for n in ([0, 1, 2] : List Nat) do
      cases := cases ++ [Json.mkObj [("kind", "last_admin"), ("input", Json.mkObj [("is_admin", isAdmin), ("others", toJson n)]),
        ("expected", Json.mkObj [("blocks", lastAdminBlocks isAdmin n)])]]
  for _ in [0:60] do
    let name ← randStr ["admin", "Admin", " ", "owner", "x", "READER", "labeler", "trainer "] 3
    cases := cases ++ [Json.mkObj [("kind", "role_name"), ("input", Json.mkObj [("name", name)]),
      ("expected", Json.mkObj [("allowed", nameAllowed name.toList)])]]
  for _ in [0:120] do
    let granted ← oPick ["*", "read", "review", "read"]
    let tok ← oPick ["read", "review", "read"]
    let strict ← randBool
    let g := granted.getD []
    let t := tok.getD []
    cases := cases ++ [Json.mkObj [("kind", "read_only"), ("input", Json.mkObj [("granted", oList granted),
      ("token_scopes", oList tok), ("strict", strict)]), ("expected", Json.mkObj [("read_only", isReadOnly g t strict)])]]
  return file "authorize" ["AetherVaultFormal/Authorize.lean"] cases

/-! ### exit_codes -/

open ExitCodes in
def exitCodesCases : Gen Json := do
  let names := (table.map Prod.fst) ++ ["no_such_code", "", "Validation"]
  let cases := names.map fun (n : String) => Json.mkObj [("input", Json.mkObj [("code", n)]), ("expected", Json.mkObj [("exit", toJson (exitCode n))])]
  return file "exit_codes" ["AetherVaultFormal/ExitCodes.lean"] cases

/-! ### stage_workers -/

open StageWorkers in
def stageWorkersCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:200] do
    let threads ← nextNat 12
    let cpus ← nextNat 70
    let pmax ← (do let k ← nextNat 20; pure (k + 1))
    let pool := poolSize threads cpus pmax
    let availP ← randBool
    let avail : Option Int ← if availP then (do let a ← nextNat 4000; pure (some ((a : Int) - 300))) else pure none
    let reserve : Int ← (do let r ← nextNat 600; pure (r : Int))
    let bufMb ← nextNat 200
    let b := budget (bufMb * 1024 * 1024 + 17)
    let hmP ← nextNat 3
    let hm : Option Nat ← if hmP == 0 then pure none else (do let h ← nextNat 10; pure (some h))
    let ncap ← nextNat 100
    let ceil ← (do let c ← nextNat 70; pure (c + 1))
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("threads", toJson threads), ("cpus", toJson cpus), ("pool_max", toJson pmax),
        ("available_mb", match avail with | some a => toJson a | none => Json.null), ("reserve_mb", toJson reserve),
        ("buffer_cap_bytes", toJson (bufMb * 1024 * 1024 + 17)), ("hard_max", match hm with | some h => toJson h | none => Json.null),
        ("native_requested", toJson ncap), ("native_ceiling", toJson ceil)]),
      ("expected", Json.mkObj [("pool", toJson pool), ("budget_mb", toJson b), ("workers", toJson (stageWorkers threads pool avail reserve b hm)),
        ("native", toJson (nativeCap ncap ceil))])]]
  return file "stage_workers" ["AetherVaultFormal/StageWorkers.lean"] cases

/-! ### ref_names -/

open RefNames in
def refNamesCases : Gen Json := do
  let pieces := ["a", "b", "main", "feat", "1", ".", "..", "/", "//", "-", "_", " ", "\\", "\n", "é", ".lock", ".git", "x"]
  let mut cases : List Json := []
  for _ in [0:300] do
    let str ← randStr pieces 7
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("name", str)]), ("expected", Json.mkObj [("valid", valid str.toList)])]]
  for str in ["", "main", "a/b", "/a", "a/", "a//b", "a..b", ".a", "a/.b", "a.lock", "a.lock/b", "a/b.lock", "x y", "a\\b",
      String.ofList (List.replicate 200 'a'), String.ofList (List.replicate 201 'a'), "ünï", "tab\there", "a/b/c-1_2.3"] do
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("name", str)]), ("expected", Json.mkObj [("valid", valid str.toList)])]]
  return file "ref_names" ["AetherVaultFormal/RefNames.lean"] cases

/-! ### path_safe -/

open PathSafe in
def pathSafeCases : Gen Json := do
  let pieces := ["a", "b", "model", ".", "..", "/", "/", "//", "\\", "C:", ".av", ".AV", "é", "\n", "\u007f", " ", "x.bin", "~"]
  let mk (str : String) : Json :=
    Json.mkObj [("input", Json.mkObj [("path", str)]), ("expected", Json.mkObj [("valid", valid str.toList)])]
  let mut cases : List Json := []
  for _ in [0:300] do
    let str ← randStr pieces 7
    cases := cases ++ [mk str]
  let rep (n : Nat) (piece : String) : String := String.join (List.replicate n piece)
  for str in ["", "a", "a/b", "/a", "a/", "a//b", "a/./b", "a/../b", "../a", "a/..", "C:/x", "C:x", "1:/x", "a\\b", ".av/x", ".AV", ".Av/y",
      "a/.av", ".avx", ".a", "tab\there", "del\u007f", "ünï/ö", rep 4096 "a", rep 4097 "a", rep 64 "a/" ++ "a", rep 63 "a/" ++ "a",
      rep 255 "a", rep 256 "a", rep 127 "é" ++ "a", rep 128 "é", "model/layer_1.safetensors"] do
    cases := cases ++ [mk str]
  return file "path_safe" ["AetherVaultFormal/PathSafe.lean"] cases

/-! ### env_quoting -/

open EnvQuoting in
def envQuotingCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:200] do
    let str ← randStr ["a", "\\", "\"", "#", " ", "=", "x", "'", "$"] 8
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("value", str)]),
      ("expected", Json.mkObj [("quoted", String.ofList (quote str.toList)), ("roundtrip", String.ofList (unquote (quote str.toList)))])]]
  return file "env_quoting" ["AetherVaultFormal/EnvQuoting.lean"] cases

/-! ### update_check -/

open UpdateCheck in
def updateCheckCases : Gen Json := do
  let render (v : Version) : String :=
    ".".intercalate (v.release.map toString) ++ (match v.pre with
      | some (k, m) => (["a", "b", "rc"].getD k "a") ++ toString m
      | none => "")
  let genV : Gen Version := do
    let n ← (do let k ← nextNat 4; pure (k + 1))
    let mut rel : List Nat := []
    for _ in [0:n] do
      rel := rel ++ [← nextNat 4]
    let hasPre ← randBool
    let pre ← if hasPre then (do let k ← nextNat 3; let m ← nextNat 3; pure (some (k, m + 1))) else pure none
    return { release := rel, pre := pre }
  let mut cases : List Json := []
  for _ in [0:300] do
    let a ← genV
    let b ← genV
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("current", render a), ("latest", render b)]),
      ("expected", Json.mkObj [("outdated", outdated a b)])]]
  return file "update_check" ["AetherVaultFormal/UpdateCheck.lean"] cases

/-! ### rate_limit -/

open RateLimit in
def rateLimitCases : Gen Json := do
  let mut cases : List Json := []
  let units := ["s", "sec", "second", "m", "min", "minute", "h", "hour", "S", "Minute", "x", "", "day", "min/x"]
  for _ in [0:200] do
    let c : Int ← (do let k ← nextNat 14; pure ((k : Int) - 3))
    let u ← pick units
    let pad ← pick ["", " ", "  "]
    let junk ← pick ["", "", "", "x", "5x", ""]
    let spec := pad ++ junk ++ toString c ++ "/" ++ u ++ pad
    let out := match parse (some spec.toList) with
      | .disabled => Json.mkObj [("kind", "disabled")]
      | .invalid => Json.mkObj [("kind", "invalid")]
      | .limit n w => Json.mkObj [("kind", "limit"), ("count", toJson n), ("window", toJson w)]
    cases := cases ++ [Json.mkObj [("kind", "parse"), ("input", Json.mkObj [("spec", spec)]), ("expected", out)]]
  for spec in ["", "  ", "off", "OFF", "disabled", "none", "abc", "10", "/minute", "3/", "-1/s"] do
    let out := match parse (some spec.toList) with
      | .disabled => Json.mkObj [("kind", "disabled")]
      | .invalid => Json.mkObj [("kind", "invalid")]
      | .limit n w => Json.mkObj [("kind", "limit"), ("count", toJson n), ("window", toJson w)]
    cases := cases ++ [Json.mkObj [("kind", "parse"), ("input", Json.mkObj [("spec", spec)]), ("expected", out)]]
  for _ in [0:60] do
    let m ← (do let k ← nextNat 5; pure (k + 1))
    let w ← (do let k ← nextNat 10; pure (k + 1))
    let mut t := 0
    let mut st : Nat × Nat := (0, 0)
    let mut times : List Nat := []
    let mut retries : List Json := []
    for i in [0:14] do
      t := t + (← nextNat 5)
      let (c, s) := if i == 0 then (0, t) else st
      let (c', s', r) := step m w c s t
      st := (c', s')
      times := times ++ [t]
      retries := retries ++ [match r with | some x => toJson x | none => Json.null]
    cases := cases ++ [Json.mkObj [("kind", "window"), ("input", Json.mkObj [("max_requests", toJson m), ("window", toJson w), ("times", toJson times)]),
      ("expected", Json.mkObj [("retry", Json.arr retries.toArray)])]]
  return file "rate_limit" ["AetherVaultFormal/RateLimit.lean"] cases

/-! ### merge -/

open Merge in
def mergeCases : Gen Json := do
  let paths := ["p0", "p1", "p2", "p3", "p4", "p5"]
  let side : Gen (String → Option Nat) := do
    let mut vals : List (Option Nat) := []
    for _ in paths do
      let k ← nextNat 4
      vals := vals ++ [if k == 0 then none else some (k - 1)]
    return fun p => match (paths.zip vals).lookup p with | some v => v | none => none
  let toObj (t : String → Option Nat) : Json :=
    Json.mkObj (paths.filterMap fun p => (t p).map fun v => (p, toJson v))
  let mut cases : List Json := []
  for _ in [0:300] do
    let b ← side
    let o ← (do let k ← nextNat 3; if k == 0 then pure b else side)
    let t ← (do let k ← nextNat 3; if k == 0 then pure b else side)
    let cs := conflicts paths b o t
    let m := mergedTree paths b o t
    let (a, r, c) := summary paths b o
    cases := cases ++ [Json.mkObj [("kind", "merge"),
      ("input", Json.mkObj [("base", toObj b), ("ours", toObj o), ("theirs", toObj t)]),
      ("expected", Json.mkObj [("merged", toObj m), ("conflicts", toJson cs), ("added", toJson a), ("removed", toJson r),
        ("changed", toJson c)])]]
  for keys in [["a"], ["code", "a"], ["artifacts"], [], ["x/code", "y"]] do
    cases := cases ++ [Json.mkObj [("kind", "flat"), ("input", Json.mkObj [("keys", toJson keys)]),
      ("expected", Json.mkObj [("flat", isFlat keys)])]]
  return file "merge" ["AetherVaultFormal/Merge.lean"] cases

/-! ### merge_base -/

open MergeBase in
def mergeBaseCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:200] do
    let n ← (do let k ← nextNat 8; pure (k + 2))
    let mut ps : List (List Nat) := []
    for i in [0:n] do
      let cnt ← (do let k ← nextNat 4; pure (if i == 0 then 0 else min k i))
      let mut mine : List Nat := []
      for _ in [0:cnt] do
        let p ← nextNat i
        if !(mine.contains p) then mine := mine ++ [p]
      ps := ps ++ [mine]
    let parentsFn : Nat → List Nat := fun i => ps.getD i []
    let o ← nextNat n
    let t ← nextNat n
    let r := mergeBase parentsFn 200 o t
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("parents", toJson ps), ("ours", toJson o), ("theirs", toJson t)]),
      ("expected", Json.mkObj [("base", match r with | some x => toJson x | none => Json.null)])]]
  return file "merge_base" ["AetherVaultFormal/MergeBase.lean"] cases

/-! ### ignore_rules -/

open IgnoreRules in
def ignoreRulesCases : Gen Json := do
  let linePieces := ["a", "b", "x", "*", "?", "**", "/", "!", "#", " ", "*.log", ".", "-", "a/"]
  let namePieces := ["a", "b", "x", "a.log", ".", "b.log", "-"]
  let mut cases : List Json := []
  for _ in [0:300] do
    let nl ← (do let k ← nextNat 4; pure (k + 1))
    let mut lines : List String := []
    for _ in [0:nl] do
      lines := lines ++ [← randStr linePieces 5]
    let nseg ← (do let k ← nextNat 3; pure (k + 1))
    let mut segs : List String := []
    for _ in [0:nseg] do
      segs := segs ++ [← pick namePieces]
    let rel := "/".intercalate segs
    let name := segs.getLast?.getD ""
    let isDir ← randBool
    let rules := parseLines (lines.map String.toList)
    cases := cases ++ [Json.mkObj [("kind", "ignored"),
      ("input", Json.mkObj [("lines", toJson lines), ("rel", rel), ("name", name), ("is_dir", isDir)]),
      ("expected", Json.mkObj [("rules", toJson rules.length), ("ignored", isIgnored rules rel.toList name.toList isDir)])]]
  for _ in [0:150] do
    let pat ← randStr ["a", "b", "*", "?", "x", ".", "log"] 5
    let nm ← randStr ["a", "b", "x", ".", "log"] 5
    cases := cases ++ [Json.mkObj [("kind", "fnmatch"), ("input", Json.mkObj [("pattern", pat), ("name", nm)]),
      ("expected", Json.mkObj [("matches", fnMatch pat.toList nm.toList)])]]
  for _ in [0:150] do
    let np ← (do let k ← nextNat 4; pure (k + 1))
    let mut pat : List String := []
    for _ in [0:np] do
      pat := pat ++ [← pick ["a", "b", "**", "*", "x?"]]
    let nq ← (do let k ← nextNat 5; pure k)
    let mut path : List String := []
    for _ in [0:nq] do
      path := path ++ [← pick ["a", "b", "x1", "xz"]]
    cases := cases ++ [Json.mkObj [("kind", "segments"), ("input", Json.mkObj [("pattern", toJson pat), ("path", toJson path)]),
      ("expected", Json.mkObj [("matches", globSegs (pat.map String.toList) (path.map String.toList))])]]
  for raw in ["a", "a ", "a  ", "a\\ ", "a\\ b", "a\\  ", " ", "", "a\\ \\ "] do
    cases := cases ++ [Json.mkObj [("kind", "strip"), ("input", Json.mkObj [("line", raw)]),
      ("expected", Json.mkObj [("stripped", String.ofList (stripTrailing raw.toList))])]]
  return file "ignore_rules" ["AetherVaultFormal/IgnoreRules.lean"] cases

/-! ### pointer -/

open Pointer in
def pointerCases : Gen Json := do
  let cr := String.singleton (Char.ofNat 13)
  let nl := String.singleton (Char.ofNat 10)
  let h1 := String.ofList (List.replicate 64 'a')
  let h2 := String.join (List.replicate 4 "0123456789abcdef")
  let magics := ["version aether-vault-pointer v1", "version aether-vault-pointer", "version aether-vault-pointer v2", "nope", ""]
  let hashes := ["hash-sha256 " ++ h1, "hash-sha256 " ++ h2, "hash-sha256 " ++ String.ofList (List.replicate 63 'a'),
    "hash-sha256 " ++ String.ofList (List.replicate 64 'A'), "hash-sha256 " ++ String.ofList (List.replicate 64 'g'), "hash-sha256 ", "hash-sha256", "", "", ""]
  let sizes := ["size 5", "size 0", "size 007", "size  5", "size -3", "size x", "size ", "size 12345678901234567890", "", ""]
  let paths := ["original-path model.pt", "original-path a b.bin", "original-path ", "", "extra line", "original-path x"]
  let seps := [nl, nl, cr ++ nl]
  let pads := ["", "", nl, "  "]
  let mut cases : List Json := []
  for i in [0:400] do
    let m ← if i % 3 == 0 then pure "version aether-vault-pointer v1" else pick magics
    let hh ← if i % 3 == 0 then pure ("hash-sha256 " ++ h1) else pick hashes
    let sz ← if i % 3 == 0 then pure "size 5" else pick sizes
    let pa ← pick paths
    let extra ← pick ["", "", hh]
    let sep ← pick seps
    let pad ← pick pads
    let content := pad ++ sep.intercalate ([m, hh, sz, pa, extra].filter (· ≠ "")) ++ pad
    let out := match parse content.toList with
      | none => Json.null
      | some p => Json.mkObj [("version", String.ofList p.version), ("hash", String.ofList p.hash), ("size", toJson p.size),
          ("path", match p.path with | some x => toJson (String.ofList x) | none => Json.null)]
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("content", content)]), ("expected", Json.mkObj [("parsed", out)])]]
  return file "pointer" ["AetherVaultFormal/IgnoreRules.lean", "AetherVaultFormal/Pointer.lean"] cases

/-! ### cas_object -/

open CasObject in
def casObjectCases : Gen Json := do
  let keys := ["a", "b", "c", "signature", "zz", "k1", "k2", "ab", "A"]
  let mut cases : List Json := []
  for _ in [0:200] do
    let n ← nextNat 6
    let mut d : Doc := []
    for _ in [0:n] do
      let k ← pick keys
      if !(d.any fun p => p.1 == k) then d := d ++ [(k, ← nextNat 100)]
    let custom ← randBool
    let ex := if custom then ["a"] else ["signature"]
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("doc", Json.mkObj (d.map fun p => (p.1, toJson p.2))),
        ("order", toJson (d.map Prod.fst)), ("exclude", toJson ex)]),
      ("expected", Json.mkObj [("bytes", bytes ex d)])]]
  return file "cas_object" ["AetherVaultFormal/CasObject.lean"] cases

/-! ### signing_canonical -/

open SigningCanonical in
def signingCanonicalCases : Gen Json := do
  let mut cases : List Json := []
  for hs in [false, true] do
    for a in [false, true] do
      for k in [false, true] do
        for sg in [false, true] do
          for v in [false, true] do
            let verdict := match decide' hs a k sg v with
              | .unsigned => "unsigned" | .unsupportedAlgo => "unsupported algo" | .malformedKey => "malformed public key"
              | .malformedSignature => "malformed signature bytes" | .mismatch => "signature mismatch" | .verified => "verified"
            cases := cases ++ [Json.mkObj [("kind", "verdict"),
              ("input", Json.mkObj [("has_signature", hs), ("algo_ok", a), ("key_ok", k), ("sig_ok", sg), ("valid", v)]),
              ("expected", Json.mkObj [("verdict", verdict)])]]
  for _ in [0:40] do
    let mut digest := ""
    for _ in [0:64] do
      digest := digest ++ (← pick ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "a", "b", "c", "d", "e", "f"])
    cases := cases ++ [Json.mkObj [("kind", "fingerprint"), ("input", Json.mkObj [("digest", digest)]),
      ("expected", Json.mkObj [("fingerprint", String.ofList (fingerprint digest.toList))])]]
  let keys := ["parent", "message", "signature", "metrics", "author", "zeta"]
  for _ in [0:100] do
    let n ← nextNat 6
    let mut d : CasObject.Doc := []
    for _ in [0:n] do
      let k ← pick keys
      if !(d.any fun p => p.1 == k) then d := d ++ [(k, ← nextNat 100)]
    cases := cases ++ [Json.mkObj [("kind", "signed_bytes"),
      ("input", Json.mkObj [("doc", Json.mkObj (d.map fun p => (p.1, toJson p.2)))]),
      ("expected", Json.mkObj [("bytes", signedBytes d)])]]
  return file "signing_canonical" ["AetherVaultFormal/CasObject.lean", "AetherVaultFormal/SigningCanonical.lean"] cases

/-! ### audit_chain -/

open AuditChain in
def auditChainCases : Gen Json := do
  let sym : Option (List Nat) → Nat → List Nat := fun prev p => prev.getD [] ++ [p]
  let mut cases : List Json := []
  for _ in [0:200] do
    let n ← (do let k ← nextNat 7; pure (k + 1))
    let payloads := List.range n
    let mut rows : List (Row Nat (List Nat)) := []
    let mut prev : Option (List Nat) := none
    for p in payloads do
      let h := sym prev p
      rows := rows ++ [⟨p, h⟩]
      prev := some h
    let op ← pick ["none", "tamper", "delete", "swap", "truncate"]
    let i ← nextNat n
    let mutated : List (Row Nat (List Nat)) := match op with
      | "tamper" => rows.mapIdx fun j r => if j == i then { r with payload := r.payload + 100 } else r
      | "delete" => rows.eraseIdx i
      | "swap" => if i + 1 < n then (rows.take i) ++ ((rows.drop i).take 2).reverse ++ (rows.drop (i + 2)) else rows
      | "truncate" => rows.take i
      | _ => rows
    let broken := brokenAt sym none mutated 0
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("rows", toJson n), ("op", op), ("index", toJson i)]),
      ("expected", Json.mkObj [("ok", broken.isNone), ("broken_index", match broken with | some b => toJson b | none => Json.null),
        ("checked", toJson (match broken with | some b => b | none => mutated.length)), ("length", toJson mutated.length)])]]
  return file "audit_chain" ["AetherVaultFormal/AuditChain.lean"] cases

/-! ### attributes -/

open Attributes in
def attributesCases : Gen Json := do
  let linePieces := ["*.pt no-chunk", "models/** no-chunk no-layer-split", "# comment", "", "*.bin chunk bogus", "*.pt", "data/* chunk",
    "  x*   no-chunk  ", "*.pt no-chunk no-chunk", "a?.bin chunk", "*.pth no-layer-split chunk"]
  let paths := ["a.pt", "models/x.bin", "data/a", "xa", "b.bin", "models/a.pt", "ab.bin", "w.pth"]
  let mut cases : List Json := []
  for _ in [0:250] do
    let nl ← (do let k ← nextNat 4; pure (k + 1))
    let mut lines : List String := []
    for _ in [0:nl] do
      lines := lines ++ [← pick linePieces]
    let path ← pick paths
    let rules := parse (lines.map String.toList)
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("lines", toJson lines), ("path", path)]),
      ("expected", Json.mkObj [("rules", toJson rules.length),
        ("flags", toJson ((flagsFor rules path.toList).map String.ofList))])]]
  return file "attributes" ["AetherVaultFormal/IgnoreRules.lean", "AetherVaultFormal/Attributes.lean"] cases

/-! ### semdiff -/

open Semdiff in
def semdiffCases : Gen Json := do
  let ps := ["p0", "p1", "p2", "p3"]
  let genEntry : Gen (Option Entry) := do
    let present ← nextNat 4
    if present == 0 then return none
    let h ← nextNat 3
    let sz ← nextNat 50
    let nl ← nextNat 4
    let mut layers : List (Nat × Nat × Nat) := []
    for i in [0:nl] do
      layers := layers ++ [(i, ← nextNat 3, ← nextNat 20)]
    let nc ← nextNat 4
    let mut chunks : List (Nat × Nat) := []
    for i in [0:nc] do
      chunks := chunks ++ [(← nextNat 6, ← nextNat 10)]
    chunks := chunks.eraseDupsBy (fun a b => a.1 == b.1)
    return some { hash := h, size := sz, layers := layers, chunks := chunks }
  let genTree : Gen (List (Option Entry)) := do
    let mut es : List (Option Entry) := []
    for _ in ps do
      es := es ++ [← genEntry]
    return es
  let toFn (es : List (Option Entry)) : Tree := fun p => match (ps.zip es).lookup p with | some e => e | none => none
  let entryJson (e : Entry) : Json := Json.mkObj [("hash", toJson e.hash), ("size", toJson e.size),
    ("layers", Json.arr (e.layers.map (fun l => Json.mkObj [("name", toJson l.1), ("hash", toJson l.2.1), ("size", toJson l.2.2)])).toArray),
    ("chunks", Json.arr (e.chunks.map (fun c => Json.mkObj [("hash", toJson c.1), ("size", toJson c.2)])).toArray)]
  let treeJson (es : List (Option Entry)) : Json :=
    Json.mkObj ((ps.zip es).filterMap fun (p, e) => e.map fun x => (p, entryJson x))
  let mut cases : List Json := []
  for i in [0:250] do
    let eo ← genTree
    let en ← if i % 5 == 0 then pure eo else genTree
    let old := toFn eo
    let new := toFn en
    let models := ps.filterMap fun p =>
      match new p with
      | some e => if e.layers.isEmpty then none else
          some (Json.mkObj [("path", p), ("layers_changed", toJson (layersChanged (old p) (new p))),
            ("layers_total", toJson (layersTotal (new p))), ("bytes_changed", toJson (bytesChanged (old p) (new p))),
            ("bytes_total", toJson ((e.layers.map fun l => l.2.2).sum))])
      | none => none
    let newC := (ps.map fun p => if (chunkHashes (new p)).isEmpty then 0 else newChunks (old p) (new p)).sum
    let reusedC := (ps.map fun p => if (chunkHashes (new p)).isEmpty then 0 else reusedChunks (old p) (new p)).sum
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("old", treeJson eo), ("new", treeJson en)]),
      ("expected", Json.mkObj [("added", toJson (added ps old new)), ("removed", toJson (removed ps old new)),
        ("changed", toJson (changed ps old new)), ("bytes_before", toJson (bytes ps old)), ("bytes_after", toJson (bytes ps new)),
        ("models", Json.arr models.toArray), ("chunks_new", toJson newC), ("chunks_reused", toJson reusedC)])]]
  return file "semdiff" ["AetherVaultFormal/Semdiff.lean"] cases

/-! ### daemon_protocol -/

open DaemonProtocol in
def daemonProtocolCases : Gen Json := do
  let pool : List (String × Bool) := [("{\"a\":1}", true), ("{\"b\":[1,2],\"c\":\"x\"}", true), ("{}", true), ("{", false),
    ("[1,", false), ("{\"argv\":[\"status\"],\"n\":null}", true)]
  let mut cases : List Json := []
  for _ in [0:120] do
    let (txt, valid) ← pick pool
    let payload := txt.toList.map Char.toNat
    let frame := be32 payload.length ++ payload
    let op ← pick ["full", "truncate", "oversize", "trailing", "short"]
    let cut ← nextNat (frame.length)
    let buf : List Nat := match op with
      | "truncate" => frame.take cut
      | "oversize" => be32 9437184 ++ [1, 2, 3]
      | "trailing" => frame ++ [7, 7, 7]
      | "short" => frame.take 3
      | _ => frame
    let kind := match decode buf with
      | .ok _ => if valid then "ok" else "malformed"
      | .oversize => "oversize"
      | .closed => "closed"
    cases := cases ++ [Json.mkObj [("kind", "frame"), ("input", Json.mkObj [("payload", txt), ("buf", toJson buf)]),
      ("expected", Json.mkObj [("outcome", kind), ("frame", toJson frame), ("valid_json", valid)])]]
  let argvPieces := ["--verbose", "--silent", "--version", "--output", "json", "--output=text", "status", "add", "x", "--output=", "-v", "commit"]
  for _ in [0:200] do
    let n ← nextNat 6
    let mut argv : List String := []
    for _ in [0:n] do
      argv := argv ++ [← pick argvPieces]
    let r := sub (argv.map String.toList)
    cases := cases ++ [Json.mkObj [("kind", "subcommand"), ("input", Json.mkObj [("argv", toJson argv)]),
      ("expected", Json.mkObj [("sub", match r with | some x => toJson (String.ofList x) | none => Json.null)])]]
  for v in ["1", "true", "TRUE", " yes ", "0", "False", "no", "", "maybe", "2", "Yes", " 0"] do
    cases := cases ++ [Json.mkObj [("kind", "flags"), ("input", Json.mkObj [("value", v)]),
      ("expected", Json.mkObj [("truthy", truthy v.toList), ("falsy", falsy v.toList)])]]
  let keyPool := ["AV_X", "AV_", "NO_COLOR", "HOME", "PATH", "av_x", "COLUMNS", "USERPROFILE", "LANG", "FORCE_COLOR", "AVX"]
  for _ in [0:40] do
    let n ← nextNat 6
    let mut keys : List String := []
    for _ in [0:n] do
      let k ← pick keyPool
      if !keys.contains k then keys := keys ++ [k]
    cases := cases ++ [Json.mkObj [("kind", "allowlist"), ("input", Json.mkObj [("keys", toJson keys)]),
      ("expected", Json.mkObj [("kept", toJson ((allowlist (keys.map String.toList)).map String.ofList))])]]
  return file "daemon_protocol" ["AetherVaultFormal/IgnoreRules.lean", "AetherVaultFormal/DaemonProtocol.lean"] cases

/-! ### rev_parse -/

open RevParse in
def revParseCases : Gen Json := do
  let pieces := ["main", "HEAD", "ab12", "~", "^", "~2", "^2", "3", "x", " ", "~0", "^0", "12", "a/b"]
  let mut cases : List Json := []
  for _ in [0:250] do
    let rev ← randStr pieces 6
    let out := match parseRev rev.toList with
      | none => Json.null
      | some (b, ops) => Json.mkObj [("base", String.ofList b),
          ("ops", Json.arr (ops.map (fun o => Json.arr #[toJson (if o.1 then "~" else "^"), toJson o.2])).toArray)]
    cases := cases ++ [Json.mkObj [("kind", "parse"), ("input", Json.mkObj [("rev", rev)]), ("expected", Json.mkObj [("parsed", out)])]]
  for _ in [0:200] do
    let n ← (do let k ← nextNat 7; pure (k + 2))
    let mut ps : List (List Nat) := []
    for i in [0:n] do
      let cnt ← (do let k ← nextNat 4; pure (if i == 0 then 0 else min k i))
      let mut mine : List Nat := []
      for _ in [0:cnt] do
        let p ← nextNat i
        if !(mine.contains p) then mine := mine ++ [p]
      ps := ps ++ [mine]
    let parentsFn : Nat → List Nat := fun i => ps.getD i []
    let start ← nextNat n
    let nops ← nextNat 4
    let mut ops : List Step := []
    for _ in [0:nops] do
      ops := ops ++ [(← randBool, ← nextNat 4)]
    let r := walk parentsFn start ops
    cases := cases ++ [Json.mkObj [("kind", "walk"),
      ("input", Json.mkObj [("parents", toJson ps), ("start", toJson start),
        ("ops", Json.arr (ops.map (fun o => Json.arr #[toJson (if o.1 then "~" else "^"), toJson o.2])).toArray)]),
      ("expected", Json.mkObj [("result", match r with | some x => toJson x | none => Json.null)])]]
  let candPool := ["abcd", "abce", "ab12", "1234", "abcdef", "ab"]
  for _ in [0:150] do
    let n ← nextNat 5
    let mut cands : List String := []
    for _ in [0:n] do
      let c ← pick candPool
      if !cands.contains c then cands := cands ++ [c]
    let pre ← pick ["ab", "abc", "abcd", "12", "zz", "abcdef", "1", "ab12"]
    let (m, hits) := RevParse.pick pre.toList (cands.map String.toList)
    cases := cases ++ [Json.mkObj [("kind", "pick"), ("input", Json.mkObj [("prefix", pre), ("candidates", toJson cands)]),
      ("expected", Json.mkObj [("match", match m with | some x => toJson (String.ofList x) | none => Json.null),
        ("hits", toJson (hits.map String.ofList))])]]
  for t in ["abcd", "ABCD", "abc", "zzzz", "0123456789abcdef", String.ofList (List.replicate 64 'a'), String.ofList (List.replicate 65 'a'),
      "ab cd", ""] do
    cases := cases ++ [Json.mkObj [("kind", "hex"), ("input", Json.mkObj [("text", t)]),
      ("expected", Json.mkObj [("hex", isHexPrefix t.toList)])]]
  return file "rev_parse" ["AetherVaultFormal/IgnoreRules.lean", "AetherVaultFormal/RevParse.lean"] cases

/-! ### gc_mark -/

open GcMark in
def gcMarkCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:200] do
    let n ← (do let k ← nextNat 6; pure (k + 1))
    let mut trees : List (List Row) := []
    for _ in [0:n] do
      let nr ← nextNat 4
      let mut rows : List Row := []
      for _ in [0:nr] do
        let hasChild ← randBool
        let child : Option Nat ← if hasChild then (do let c ← nextNat n; pure (some c)) else pure none
        let hasObj ← randBool
        let obj : Option Nat ← if hasObj then (do let o ← nextNat 6; pure (some (100 + o))) else pure none
        let nl ← nextNat 3
        let mut ls : List Nat := []
        for _ in [0:nl] do
          ls := ls ++ [200 + (← nextNat 6)]
        let nk ← nextNat 3
        let mut ks : List Nat := []
        for _ in [0:nk] do
          ks := ks ++ [300 + (← nextNat 6)]
        let nb ← nextNat 3
        let mut bs : List Nat := []
        for _ in [0:nb] do
          bs := bs ++ [400 + (← nextNat 6)]
        rows := rows ++ [{ child := child, object := obj, layers := ls, chunks := ks, blocks := bs }]
      trees := trees ++ [rows]
    let tm : Nat → List Row := fun t => trees.getD t []
    let root ← nextNat (n + 1)
    let alive := ((markWalk tm 500 [root] [] []).2).eraseDups.mergeSort (· ≤ ·)
    let rowJson (r : Row) : Json := Json.mkObj [("child", match r.child with | some c => toJson c | none => Json.null),
      ("object", match r.object with | some o => toJson o | none => Json.null), ("layers", toJson r.layers), ("chunks", toJson r.chunks),
      ("blocks", toJson r.blocks)]
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("trees", Json.arr (trees.map fun rows => Json.arr (rows.map rowJson).toArray).toArray),
        ("root", toJson root)]),
      ("expected", Json.mkObj [("alive", toJson alive)])]]
  return file "gc_mark" ["AetherVaultFormal/GcMark.lean"] cases

/-! ### cdc -/

open Cdc in
def cdcCases : Gen Json := do
  let params : List (Nat × Nat × Nat) := [(4, 8, 16), (2, 4, 8), (8, 16, 64), (1, 2, 4), (16, 32, 32), (5, 10, 40), (3, 12, 12), (6, 7, 9)]
  let mut cases : List Json := []
  for _ in [0:300] do
    let (mn, avg, mx) ← pick params
    let len ← nextNat 400
    let alpha ← pick [2, 16, 256]
    let mut bytes : List Nat := []
    for _ in [0:len] do
      bytes := bytes ++ [← nextNat alpha]
    let cs := cuts (init mn avg mx len) bytes
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("min", toJson mn), ("avg", toJson avg), ("max", toJson mx), ("bytes", toJson bytes)]),
      ("expected", Json.mkObj [("sizes", toJson (if len == 0 then [] else sizes cs len))])]]
  let gearHead := (gearList.take 4).map fun g => toJson g.toNat
  cases := cases ++ [Json.mkObj [("kind", "gear"), ("input", Json.mkObj [("n", toJson 4)]), ("expected", Json.mkObj [("head", Json.arr gearHead.toArray)])]]
  return file "cdc" ["AetherVaultFormal/Cdc.lean"] cases

/-! ### plans -/

def stateName : Plans.State → String
  | .active => "active"
  | .grace => "grace"
  | .readOnly => "read_only"
  | .expired => "expired"

/-- A time on or one second around a whole day, so every boundary gets hit. -/
def planTime : Gen Nat := do
  let d ← pick [0, 1, 3, 6, 7, 8, 13, 14, 15, 89, 90, 91, 96, 97, 98, 103, 104, 105, 200]
  let base := (d + 200) * Plans.day
  let j ← pick [0, 0, 1, 2]
  return base + j - 1

def plansCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:500] do
    let count ← nextNat 4
    let mut sources : List Plans.Source := []
    for _ in [0:count] do
      let kind ← pick ["license", "subscription", "trial"]
      let kindValue : Plans.Kind := if kind == "license" then .license else if kind == "trial" then .trial else .subscription
      let plan ← pick ["pro", "team", "enterprise"]
      let ends ← if (← randBool) then some <$> planTime else pure none
      let failed ← if (← nextNat 4) == 0 then some <$> planTime else pure none
      sources := sources ++ [⟨kindValue, plan, ends, failed⟩]
    let now ← planTime
    let staff := (← nextNat 12) == 0
    let out := Plans.effectivePlan sources now staff
    let inputs := sources.map fun s => Json.mkObj [("kind", Plans.kindName s.kind), ("plan", s.plan),
      ("ends_at", toJson s.endsAt), ("failed_at", toJson s.failedAt)]
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("sources", Json.arr inputs.toArray), ("now", toJson now), ("staff", staff)]),
      ("expected", Json.mkObj [("plan", out.plan), ("source", out.source), ("state", stateName out.state),
        ("states", toJson (sources.map fun s => stateName (Plans.accessState s now)))])]]
  return file "plans" ["AetherVaultFormal/Plans.lean"] cases

def all : List (String × Gen Json) :=
  [("policy_gate", policyGate), ("freeze_gate", freezeGate), ("review_gate", reviewGate), ("budget", budgetCases),
   ("authorize", authorizeCases), ("exit_codes", exitCodesCases), ("stage_workers", stageWorkersCases),
   ("ref_names", refNamesCases), ("env_quoting", envQuotingCases), ("update_check", updateCheckCases), ("rate_limit", rateLimitCases),
   ("merge", mergeCases), ("merge_base", mergeBaseCases), ("ignore_rules", ignoreRulesCases),
   ("pointer", pointerCases), ("cas_object", casObjectCases), ("signing_canonical", signingCanonicalCases),
   ("audit_chain", auditChainCases), ("attributes", attributesCases),
   ("semdiff", semdiffCases), ("daemon_protocol", daemonProtocolCases), ("rev_parse", revParseCases), ("gc_mark", gcMarkCases), ("cdc", cdcCases),
   ("plans", plansCases), ("path_safe", pathSafeCases)]

end AetherVaultFormal.GenCases

open AetherVaultFormal.GenCases in
def main (args : List String) : IO UInt32 := do
  let outDir : System.FilePath := args.headD "cases"
  IO.FS.createDirAll outDir
  let mut seed := 20261209
  for (name, gen) in all do
    let (json, _) := gen.run seed
    IO.FS.writeFile (outDir / (s!"{name}.json")) (json.pretty 120 ++ "
")
    IO.println (s!"wrote {name}.json")
    seed := seed + 1
  return 0
