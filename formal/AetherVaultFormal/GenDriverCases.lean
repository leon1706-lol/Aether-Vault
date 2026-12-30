import AetherVaultFormal.DriverReadPlan
import AetherVaultFormal.DriverSnapshot
import AetherVaultFormal.DriverServe
import AetherVaultFormal.DriverPaths
import AetherVaultFormal.DriverLifecycle
import AetherVaultFormal.DriverIpcAuth
import AetherVaultFormal.DriverConfig
import AetherVaultFormal.DriverCapability
import AetherVaultFormal.DriverRetry
import AetherVaultFormal.DriverConnections
import AetherVaultFormal.DriverBandwidth
import AetherVaultFormal.DriverAdmission
import AetherVaultFormal.DriverCoalesce
import AetherVaultFormal.DriverEvict
import AetherVaultFormal.DriverRangeWindow
import AetherVaultFormal.DriverHashOnce
import AetherVaultFormal.DriverGrants
import AetherVaultFormal.DriverBlocks
import AetherVaultFormal.DriverVerifyLevel
import AetherVaultFormal.DriverIndexRebuild
import AetherVaultFormal.DriverSweep
import AetherVaultFormal.DriverConcurrent
import AetherVaultFormal.DriverProgress
import AetherVaultFormal.DriverCrash
import AetherVaultFormal.DriverMountIndex
import AetherVaultFormal.DriverJobExpiry
import AetherVaultFormal.DriverHotCopy
import AetherVaultFormal.DriverReadahead
import AetherVaultFormal.DriverPinned
import AetherVaultFormal.DriverUnmount
import AetherVaultFormal.DriverOverlay
import AetherVaultFormal.DriverJournal
import AetherVaultFormal.GgufLayout
import AetherVaultFormal.DriverTensorView
import AetherVaultFormal.DriverTune
import AetherVaultFormal.DriverCpuPlan
import AetherVaultFormal.ObjectCodec
import AetherVaultFormal.DriverHistory
import AetherVaultFormal.DriverReceipt
import AetherVaultFormal.DriverCheckpoint
import AetherVaultFormal.DriverReplay
import AetherVaultFormal.DriverRestorePoint
import AetherVaultFormal.DriverSafeMode
import AetherVaultFormal.DriverRepair
import AetherVaultFormal.DriverRing
import AetherVaultFormal.DriverGpuBatch
import AetherVaultFormal.DriverSwap
import AetherVaultFormal.DriverSave
import AetherVaultFormal.DriverShare
import AetherVaultFormal.DriverLayout
import AetherVaultFormal.DriverUrl
import AetherVaultFormal.DriverGuarantee
import AetherVaultFormal.DriverDiffTree
import AetherVaultFormal.DriverProvenance
import AetherVaultFormal.DriverHint
import AetherVaultFormal.DriverAgent
import AetherVaultFormal.DriverArchive
import AetherVaultFormal.DriverSeal
import AetherVaultFormal.DriverWorkload
import AetherVaultFormal.DriverPolicy
import AetherVaultFormal.DriverPairing
import AetherVaultFormal.DriverPeer
import AetherVaultFormal.DriverFabric
import AetherVaultFormal.DriverWriteback
import AetherVaultFormal.DriverLake
import AetherVaultFormal.DriverKernel
import AetherVaultFormal.DriverLazyBlocks
import AetherVaultFormal.DriverQuiet
import AetherVaultFormal.DriverRefresh
import AetherVaultFormal.DriverIpcFrame
import Lean.Data.Json
import AetherVaultFormal.DriverFastPath

/-!
# Differential cases for AV Driver

`lake env lean --run AetherVaultFormal/GenDriverCases.lean <out-dir>` (run by `av prove --regen-cases`, or alone with
`--driver-only`) evaluates every Driver model on seeded pseudo-random inputs plus fixed edge cases and writes
`<out-dir>/driver_<target>.json`. `tests/test_formal_differential_driver.py` feeds the same inputs to the Python rules
(and, for the C++ ones, to the native module).
-/

open Lean

namespace AetherVaultFormal.GenDriverCases

abbrev Gen := StateM Nat

def nextNat (bound : Nat) : Gen Nat := do
  let s ← get
  let s' := (s * 6364136223846793005 + 1442695040888963407) % 18446744073709551616
  set s'
  return (s' / 8589934592) % (max bound 1)

def randBool : Gen Bool := do return (← nextNat 2) == 1

def pick {β : Type} [Inhabited β] (xs : List β) : Gen β := do
  return xs.getD (← nextNat xs.length) default

def file (target : String) (specs : List String) (cases : List Json) : Json :=
  Json.mkObj [("target", target), ("spec_files", toJson specs), ("cases", Json.arr cases.toArray)]

def optJ : Option Nat → Json
  | some n => toJson n
  | none => Json.null

/-! ### driver_read_plan -/

open DriverReadPlan in
def readPlanCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 9
    let mut sizes : List Nat := []
    for _ in [0:n] do
      let big ← nextNat 8
      let k ← nextNat 9
      sizes := sizes ++ [if big == 0 then 0 else k + 1]
    let total := sizes.foldl (· + ·) 0
    let off ← nextNat (total + 4)
    let len ← nextNat (total + 4)
    let es := plan sizes off len
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("sizes", toJson sizes), ("offset", toJson off), ("length", toJson len)]),
      ("expected", Json.mkObj [("plan", Json.arr (es.map fun e => toJson [e.1, e.2.1, e.2.2]).toArray)])]]
  for (sizes, off, len) in [([], 0, 0), ([], 3, 3), ([0], 0, 1), ([5], 0, 5), ([5], 5, 1), ([5], 4, 1), ([0, 0, 3, 0], 0, 3),
      ([1, 1, 1], 1, 1), ([1, 1, 1], 0, 99), ([4, 4], 2, 4), ([4, 4], 0, 0)] do
    let es := plan sizes off len
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("sizes", toJson sizes), ("offset", toJson off), ("length", toJson len)]),
      ("expected", Json.mkObj [("plan", Json.arr (es.map fun e => toJson [e.1, e.2.1, e.2.2]).toArray)])]]
  return file "driver_read_plan" ["AetherVaultFormal/DriverReadPlan.lean"] cases


/-! ### driver_snapshot -/

open DriverSnapshot in
def snapshotCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 6
    let mut spans : List (Nat × Nat) := []
    let mut next := 0
    for _ in [0:n] do
      let roll ← nextNat 12
      let sz ← nextNat 6
      let off := if roll == 0 then next + 1 else if roll == 1 then next - (min next 1) else next
      spans := spans ++ [(off, sz)]
      next := off + sz
    let sumTotal := total spans
    let wrong ← nextNat 6
    let size := if wrong == 0 then sumTotal + 1 else if wrong == 1 then sumTotal - (min sumTotal 1) else sumTotal
    let out := match problem size spans with
      | none => Json.null
      | some .gap => Json.str "piece_gap"
      | some .sum => Json.str "piece_sum"
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("size", toJson size), ("spans", toJson (spans.map fun p => [p.1, p.2]))]),
      ("expected", Json.mkObj [("problem", out)])]]
  return file "driver_snapshot" ["AetherVaultFormal/DriverSnapshot.lean"] cases

/-! ### driver_serve -/

open DriverServe in
def serveCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let key ← nextNat 3
    let n ← nextNat 14
    let mut evs : List Event := []
    for _ in [0:n] do
      let k ← nextNat 8
      let d ← nextNat 3
      evs := evs ++ [match k with
        | 0 => Event.fetch | 1 => Event.fetch | 2 => Event.arrive d | 3 => Event.arrive d | 4 => Event.check
        | 5 => Event.check | 6 => (if d == 0 then Event.evict else if d == 1 then Event.fail else Event.retry) | _ => Event.fetch]
    let s := run key init evs
    let phase := match s.phase with
      | .missing => "missing" | .fetching => "fetching" | .checking => "checking" | .ready => "ready" | .failed => "failed"
    let evJ := evs.map fun e => match e with
      | .fetch => toJson ["fetch"] | .arrive d => Json.arr #[Json.str "arrive", toJson d] | .check => toJson ["check"]
      | .evict => toJson ["evict"] | .fail => toJson ["fail"] | .retry => toJson ["retry"]
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("key", toJson key), ("events", Json.arr evJ.toArray)]),
      ("expected", Json.mkObj [("phase", Json.str phase), ("content", optJ s.content), ("serve", Json.bool (canServe s))])]]
  return file "driver_serve" ["AetherVaultFormal/DriverServe.lean"] cases

/-! ### driver_paths -/

open DriverPaths in
def pathsCases : Gen Json := do
  let names : List String := ["a", "b", "A", "B", "ab", "Ab", "..", ".", "", "a/b", "x", "X"]
  let mut cases : List Json := []
  for _ in [0:2200] do
    let tn ← nextNat 7
    let mut tree : List Path := []
    for _ in [0:tn] do
      let pn ← nextNat 4
      let mut p : Path := []
      for _ in [0:pn] do
        let nm ← pick names
        p := p ++ [nm.toList]
      tree := tree ++ [p]
    let rn ← nextNat 4
    let mut req : Path := []
    for _ in [0:rn] do
      let nm ← pick names
      req := req ++ [nm.toList]
    let useMember ← randBool
    let which ← nextNat tree.length
    let req2 := if useMember && !tree.isEmpty then tree.getD which [] else req
    let fold : List Char → List Char := fun n => n.map Char.toLower
    let strs : Path → Json := fun p => toJson (p.map String.ofList)
    let found := lookup tree req2
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("tree", Json.arr (tree.map strs).toArray), ("request", strs req2)]),
      ("expected", Json.mkObj [("found", match found with | some r => strs r | none => Json.null),
        ("good", Json.bool (goodPath req2)),
        ("collisions", Json.arr ((collisions fold tree).map fun c => Json.arr #[strs c.1, strs c.2]).toArray)])]]
  return file "driver_paths" ["AetherVaultFormal/DriverPaths.lean"] cases

/-! ### driver_lifecycle -/

open DriverLifecycle in
def lifecycleCases : Gen Json := do
  let all : List (String × Event) := [("install", .install), ("enable", .enable), ("disable", .disable), ("uninstall", .uninstall),
    ("start", .start), ("stop", .stop), ("crash", .crash), ("idle_exit", .idleExit), ("switch_off", .switchOff), ("switch_on", .switchOn)]
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 16
    let mut evs : List (String × Event) := []
    for _ in [0:n] do
      let k ← nextNat 12
      -- weight the useful events higher so that active, running states are reached often
      let idx := if k == 10 then 0 else if k == 11 then 1 else k
      evs := evs ++ [all.getD idx ("install", .install)]
    let s := run init (evs.map Prod.snd)
    let phase := match s.phase with | .notInstalled => "not_installed" | .inactive => "inactive" | .active => "active"
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("events", toJson (evs.map Prod.fst))]),
      ("expected", Json.mkObj [("phase", Json.str phase), ("running", Json.bool s.running), ("off", Json.bool s.off)])]]
  return file "driver_lifecycle" ["AetherVaultFormal/DriverLifecycle.lean"] cases

/-! ### driver_ipc_auth -/

open DriverIpcAuth in
def ipcAuthCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let w ← nextNat 6
    let c ← nextNat 5
    let n ← nextNat 14
    let mut now := 0
    let mut seen : Seen := []
    let mut reqs : List Json := []
    let mut verdicts : List Json := []
    for _ in [0:n] do
      now := now + (← nextNat 4)
      let nonce ← nextNat 6
      let skew ← nextNat 9
      let ts := now + skew - (min now 4)
      let mac ← nextNat 8
      let r : Req := ⟨nonce, ts, now, mac != 0⟩
      let (v, seen') := decide' w c seen r
      seen := seen'
      reqs := reqs ++ [Json.mkObj [("nonce", toJson nonce), ("ts", toJson ts), ("now", toJson now), ("mac_ok", Json.bool r.macOk)]]
      verdicts := verdicts ++ [Json.str (match v with | .accept => "accept" | .badMac => "bad_mac" | .stale => "stale" | .replay => "replay" | .busy => "busy")]
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("window", toJson w), ("cap", toJson c), ("requests", Json.arr reqs.toArray)]),
      ("expected", Json.mkObj [("verdicts", Json.arr verdicts.toArray), ("seen", toJson (seen.map fun e => [e.1, e.2]))])]]
  return file "driver_ipc_auth" ["AetherVaultFormal/DriverIpcAuth.lean"] cases


/-! ### driver_config -/

open DriverConfig in
def configCases : Gen Json := do
  let keys : List String := ["workers", "requests", "disk_cache_gb", "min_free_gb", "bogus", "profile"]
  let mut cases : List Json := []
  for _ in [0:2200] do
    let tn ← nextNat 5
    let mut table : Table := []
    let mut names : List String := []
    for _ in [0:tn] do
      let k ← pick keys
      if !names.contains k then
        names := names ++ [k]
        let lo ← nextNat 3
        let span ← nextNat 8
        table := table ++ [(k, ((lo : Nat) : Int), ((lo + span : Nat) : Int))]
    let en ← nextNat 6
    let mut entries : List (String × Int) := []
    for _ in [0:en] do
      let k ← pick keys
      let v ← nextNat 14
      let neg ← randBool
      entries := entries ++ [(k, if neg && v > 0 then -(v : Int) else (v : Int))]
    let each := entries.map fun e => entryOk table e.1 e.2
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("table", Json.arr (table.map fun e => Json.arr #[Json.str e.1, toJson e.2.1, toJson e.2.2]).toArray),
        ("entries", Json.arr (entries.map fun e => Json.arr #[Json.str e.1, toJson e.2]).toArray)]),
      ("expected", Json.mkObj [("each", Json.arr (each.map Json.bool).toArray), ("all", Json.bool (allOk table entries))])]]
  return file "driver_config" ["AetherVaultFormal/DriverConfig.lean"] cases


/-! ### driver_capability -/

open DriverCapability in
def capabilityCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 6
    let mut layers : List Nat := []
    for _ in [0:n] do
      let l ← nextNat 3
      layers := layers ++ [l]
    let a1 ← nextNat 3
    let a2 ← nextNat 4
    let b1 ← nextNat 3
    let b2 ← nextNat 4
    let out := match negotiate (a1, a2) (b1, b2) with
      | none => Json.null
      | some c => Json.arr #[toJson c.1, toJson c.2]
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("layers", toJson layers), ("a", toJson [a1, a2]), ("b", toJson [b1, b2])]),
      ("expected", Json.mkObj [("effective", toJson (effective layers)), ("negotiated", out)])]]
  return file "driver_capability" ["AetherVaultFormal/DriverCapability.lean"] cases

/-! ### driver_retry -/

open DriverRetry in
def retryCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let attempts ← nextNat 9
    let base ← nextNat 600
    let cap ← nextNat 9000
    let total ← nextNat 70000
    let status ← pick [0, 200, 401, 403, 404, 408, 429, 500, 501, 502, 503, 504, 599]
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("attempts", toJson attempts), ("base", toJson base), ("cap", toJson cap), ("total", toJson total), ("status", toJson status)]),
      ("expected", Json.mkObj [("schedule", toJson (schedule attempts base cap total)), ("retryable", toJson (retryable status))])]]
  return file "driver_retry" ["AetherVaultFormal/DriverRetry.lean"] cases

/-! ### driver_bandwidth -/

open DriverBandwidth in
def bandwidthCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let burst ← nextNat 200
    let rate ← nextNat 6
    let t0 ← nextNat (burst + 1)
    let n ← nextNat 12
    let mut evs : List Ev := []
    let mut raw : List Json := []
    for _ in [0:n] do
      let isTick ← randBool
      let amount ← nextNat 120
      if isTick then
        evs := evs ++ [Ev.tick amount]
        raw := raw ++ [Json.arr #[toJson "tick", toJson amount]]
      else
        evs := evs ++ [Ev.take amount]
        raw := raw ++ [Json.arr #[toJson "take", toJson amount]]
    let r := run burst rate t0 0 evs
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("burst", toJson burst), ("rate", toJson rate), ("tokens", toJson t0), ("events", Json.arr raw.toArray)]),
      ("expected", Json.mkObj [("tokens", toJson r.1), ("granted", toJson r.2)])]]
  return file "driver_bandwidth" ["AetherVaultFormal/DriverBandwidth.lean"] cases

/-! ### driver_admission -/

open DriverAdmission in
def admissionCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let w ← nextNat 6
    let lim ← nextNat 200
    let running ← nextNat 7
    let inflight ← nextNat 250
    let size ← nextNat 300
    let n ← nextNat 8
    let mut classes : List Nat := []
    for _ in [0:n] do
      classes := classes ++ [← nextNat 4]
    let picked := match pk 0 classes with
      | none => Json.null
      | some p => toJson p.1
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("workers", toJson w), ("limit", toJson lim), ("running", toJson running), ("inflight", toJson inflight),
                            ("size", toJson size), ("classes", toJson classes)]),
      ("expected", Json.mkObj [("start", toJson (mayStart w lim running inflight size)), ("pick", picked)])]]
  return file "driver_admission" ["AetherVaultFormal/DriverAdmission.lean"] cases

/-! ### driver_coalesce -/

open DriverCoalesce in
def coalesceCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 14
    let mut events : List String := []
    let mut s := init
    let mut fx : List String := []
    for _ in [0:n] do
      let k ← nextNat 3
      let (name, ev) := match k with
        | 0 => ("join", Ev.join)
        | 1 => ("leave", Ev.leave)
        | _ => ("finish", Ev.finish)
      let r := step s ev
      s := r.1
      events := events ++ [name]
      fx := fx ++ [match r.2 with | .none => "none" | .start => "start" | .cancel => "cancel" | .deliver => "deliver"]
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("events", toJson events)]),
      ("expected", Json.mkObj [("waiters", toJson s.waiters), ("running", toJson s.running), ("effects", toJson fx)])]]
  return file "driver_coalesce" ["AetherVaultFormal/DriverCoalesce.lean"] cases

/-! ### driver_evict -/

open DriverEvict in
def evictCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 9
    let mut raw : List Json := []
    let mut es : List Entry := []
    let mut total := 0
    for i in [0:n] do
      let size ← nextNat 40
      let prot ← nextNat 3
      es := es ++ [(i, size, prot == 0)]
      total := total + size
      raw := raw ++ [Json.arr #[toJson size, toJson (prot == 0)]]
    let target ← nextNat (total + 10)
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("entries", Json.arr raw.toArray), ("target", toJson target)]),
      ("expected", Json.mkObj [("dropped", toJson ((go target total es).map (·.1)))])]]
  return file "driver_evict" ["AetherVaultFormal/DriverEvict.lean"] cases

/-! ### driver_segments -/

open DriverEvict in
def segmentCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 9
    let mut sizes : List Nat := []
    for _ in [0:n] do
      sizes := sizes ++ [(← nextNat 40)]
    let budget ← nextNat 200
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("sizes", toJson sizes), ("budget", toJson budget)]),
      ("expected", Json.mkObj [("stay", toJson (stay (budget * 80 / 100) 0 sizes))])]]
  return file "driver_segments" ["AetherVaultFormal/DriverEvict.lean"] cases

/-! ### driver_droporder -/

open DriverEvict in
def dropOrderCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let mut pair : List Json := []
    let mut keys : List Key := []
    for _ in [0:2] do
      let priority ← nextNat 3
      let expected ← nextNat 2
      let again ← nextNat 2
      let used ← nextNat 4
      keys := keys ++ [{ priority := priority, expected := expected == 0, again := again == 0, used := used }]
      pair := pair ++ [Json.arr #[toJson priority, toJson (expected == 0), toJson (again == 0), toJson used]]
    let first := keys[0]!
    let second := keys[1]!
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("pair", Json.arr pair.toArray)]),
      ("expected", Json.mkObj [("before", toJson (before first second))])]]
  return file "driver_droporder" ["AetherVaultFormal/DriverEvict.lean"] cases

/-! ### driver_grants -/

open DriverGrants in
def grantsCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 8
    let mut gs : List Grant := []
    let mut raw : List Json := []
    for _ in [0:n] do
      let s ← nextNat 3
      let d ← nextNat 4
      let e ← nextNat 20
      gs := gs ++ [(s, d, e)]
      raw := raw ++ [Json.arr #[toJson s, toJson d, toJson e]]
    let scope ← nextNat 3
    let digest ← nextNat 4
    let now ← nextNat 22
    let enc (xs : List Grant) : Json := Json.arr (xs.map (fun g => Json.arr #[toJson g.1, toJson g.2.1, toJson g.2.2])).toArray
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("grants", Json.arr raw.toArray), ("scope", toJson scope), ("digest", toJson digest), ("now", toJson now)]),
      ("expected", Json.mkObj [("allowed", toJson (allowed gs scope digest now)), ("revoked", enc (revoke gs scope)),
                               ("expired", enc (expire gs now))])]]
  return file "driver_grants" ["AetherVaultFormal/DriverGrants.lean"] cases

/-! ### driver_blocks -/

open DriverBlocks in
def blocksCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 70
    let b := (← nextNat 9) + 1
    let m ← nextNat 6
    let mut hashes : List Nat := []
    for _ in [0:m] do
      hashes := hashes ++ [← nextNat 4]
    let i ← nextNat 8
    let d ← nextNat 4
    let e ← nextNat 3
    let a ← nextNat 3
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("size", toJson n), ("block", toJson b), ("hashes", toJson hashes), ("index", toJson i), ("digest", toJson d),
                            ("expected", toJson e), ("actual", toJson a)]),
      ("expected", Json.mkObj [("layout", Json.arr ((layout n b).map (fun p => Json.arr #[toJson p.1, toJson p.2])).toArray),
                               ("serve", toJson (serveOk hashes i d)), ("list", toJson (listOk e a))])]]
  return file "driver_blocks" ["AetherVaultFormal/DriverBlocks.lean"] cases

/-! ### driver_verifylevel -/

open DriverVerifyLevel in
def verifyLevelCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let u ← nextNat 3
    let c ← nextNat 3
    let m ← nextNat 3
    let l ← nextNat 3
    let f ← nextNat 2
    let k ← nextNat 2
    let s ← nextNat 2
    let z ← nextNat 2
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("user", toJson u), ("company", toJson c), ("mount", toJson m), ("level", toJson l),
                            ("first", toJson (f == 1)), ("checked", toJson (k == 1)), ("stamp", toJson (s == 1)),
                            ("sealed", toJson (z == 1))]),
      ("expected", Json.mkObj [("effective", toJson (effective u c m)),
                               ("verify", toJson (mustVerify l (f == 1) (k == 1) (s == 1) (z == 1)))])]]
  return file "driver_verifylevel" ["AetherVaultFormal/DriverVerifyLevel.lean"] cases

/-! ### driver_indexrebuild, driver_jobexpiry -/

open DriverIndexRebuild in
def indexRebuildCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 7
    let mut files : List (Nat × Nat × Bool) := []
    for i in [0:n] do
      let len ← nextNat 3
      let isF ← nextNat 2
      files := files ++ [(i, 62 + len, isF == 1)]
    let l ← nextNat 4
    let f ← nextNat 2
    let k ← nextNat 2
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("files", Json.arr (files.map (fun x => Json.arr #[toJson x.1, toJson x.2.1, toJson x.2.2])).toArray),
                            ("len", toJson (62 + l)), ("is_file", toJson (f == 1)), ("intact", toJson (k == 1))]),
      ("expected", Json.mkObj [("rebuild", toJson (rebuild files)), ("usable", toJson (usable (62 + l) (f == 1) (k == 1)))])]]
  return file "driver_indexrebuild" ["AetherVaultFormal/DriverIndexRebuild.lean"] cases

open DriverJobExpiry in
def jobExpiryCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 6
    let mut holds : List (Nat × Bool × Nat) := []
    for _ in [0:n] do
      let e ← nextNat 12
      let r ← nextNat 2
      let i ← nextNat 4
      holds := holds ++ [(e, r == 1, i)]
    let now ← nextNat 12
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("now", toJson now),
                            ("holds", Json.arr (holds.map (fun x => Json.arr #[toJson x.1, toJson x.2.1, toJson x.2.2])).toArray)]),
      ("expected", Json.mkObj [("kept", toJson (kept now holds))])]]
  return file "driver_jobexpiry" ["AetherVaultFormal/DriverJobExpiry.lean"] cases

/-! ### driver_hotcopy -/

open DriverHotCopy in
def hotCopyCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let p ← nextNat 2
    let r ← nextNat 5
    let v ← nextNat 2
    let s ← nextNat 2
    let o ← nextNat 4
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("performance", toJson (p == 1)), ("reads", toJson r), ("verified", toJson (v == 1)),
                            ("same", toJson (s == 1)), ("others", toJson o)]),
      ("expected", Json.mkObj [("wanted", toJson (wanted (p == 1) r)), ("visible", toJson (visible (v == 1) (s == 1))),
                               ("remove", toJson (mayRemove o))])]]
  return file "driver_hotcopy" ["AetherVaultFormal/DriverHotCopy.lean"] cases

/-! ### driver_readahead, driver_pinned, driver_unmount -/

open DriverReadahead in
def readaheadCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let e ← nextNat 2
    let p ← nextNat 2
    let r ← nextNat 5
    let b ← nextNat 20
    let n ← nextNat 20
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("enabled", toJson (e == 1)), ("pressure", toJson (p == 1)), ("reads", toJson r), ("bytes", toJson b), ("budget", toJson n)]),
      ("expected", toJson (window (e == 1) (p == 1) r b n))]]
  return file "driver_readahead" ["AetherVaultFormal/DriverReadahead.lean"] cases

open DriverPinned in
def pinnedCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let c ← nextNat 5
    let n ← nextNat 7
    let mut es : List (Nat × Nat) := []
    for _ in [0:n] do
      es := es ++ [((← nextNat 4), (← nextNat 5))]
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("commit", toJson c), ("events", Json.arr (es.map (fun x => Json.arr #[toJson x.1, toJson x.2])).toArray)]),
      ("expected", toJson (run c es))]]
  return file "driver_pinned" ["AetherVaultFormal/DriverPinned.lean"] cases

open DriverUnmount in
def unmountCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let s ← nextNat 3
    let d ← nextNat 2
    let x ← nextNat 2
    let r ← nextNat 4
    let dl ← nextNat 2
    let f := finish s r (dl == 1)
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("state", toJson s), ("dirty", toJson (d == 1)), ("discard", toJson (x == 1)), ("running", toJson r), ("deadline", toJson (dl == 1))]),
      ("expected", Json.mkObj [("read", toJson (mayStartRead s)), ("begin", toJson (beginUnmount s (d == 1) (x == 1))),
                               ("finish", Json.arr #[toJson f.1, toJson f.2])])]]
  return file "driver_unmount" ["AetherVaultFormal/DriverUnmount.lean"] cases

/-! ### driver_overlay -/

open DriverOverlay in
def overlayCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n := 1 + (← nextNat 5)
    let mut base : Tree := []
    for _ in [0:n] do
      let present ← nextNat 2
      let c ← nextNat 4
      base := base ++ [if present == 1 then some c else none]
    let k ← nextNat 7
    let mut ops : List (Nat × Nat × Nat) := []
    for _ in [0:k] do
      let kind ← nextNat 3
      let i ← nextNat n
      let j ← nextNat n
      let w ← nextNat 4
      ops := ops ++ [(kind, i, if kind == 0 then w else j)]
    let view := run base ops
    let tip ← nextNat 3
    let cur ← nextNat 3
    let nw ← nextNat 2
    let opt (x : Option Nat) : Json := match x with | some c => toJson c | none => Json.null
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("base", Json.arr (base.map opt).toArray),
                            ("ops", Json.arr (ops.map (fun o => Json.arr #[toJson o.1, toJson o.2.1, toJson o.2.2])).toArray),
                            ("tip", toJson tip), ("current", toJson cur), ("is_new", toJson (nw == 1))]),
      ("expected", Json.mkObj [("view", Json.arr (view.map opt).toArray),
                               ("diff", Json.arr ((diff base view).map (fun c => match c with | none => Json.null | some v => Json.arr #[opt v])).toArray),
                               ("gate", toJson (gate tip cur (nw == 1)))])]]
  return file "driver_overlay" ["AetherVaultFormal/DriverOverlay.lean"] cases

/-! ### driver_journal -/

open DriverJournal in
def journalCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 12
    let mut log : List Rec := []
    for _ in [0:n] do
      let k ← nextNat 3
      let a ← nextNat 6
      log := log ++ [((if k == 0 then 1 else 0), a)]
    let rec2 (rs : List Rec) : Json := Json.arr (rs.map (fun r => Json.arr #[toJson r.1, toJson r.2])).toArray
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("log", rec2 log)]),
      ("expected", Json.mkObj [("recover", toJson (recover log)), ("canon", rec2 (canon log))])]]
  return file "driver_journal" ["AetherVaultFormal/DriverJournal.lean"] cases

/-! ### gguf_layout -/

open GgufLayout in
def ggufCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let pick ← nextNat 8
    let alignment := [1, 2, 4, 8, 32, 0, 3, 32].getD pick 32
    let headerEnd := (← nextNat 120) + 1
    let count ← nextNat 6
    let bend ← nextNat 5
    let mut offsets : List Nat := []
    let mut at_ := 0
    for _ in [0:count] do
      let step ← nextNat 4
      let odd ← nextNat 12
      at_ := at_ + (if bend == 0 then 0 else (step + 1)) * (if alignment == 0 then 1 else alignment)
      offsets := (if odd == 0 then at_ + 1 else at_) :: offsets
    let slack ← nextNat 90
    let total := if bend == 1 then slack * 2 else dataStart headerEnd (if alignment == 0 then 1 else alignment) + at_ + slack
    let expected := match pieceSizes headerEnd alignment total offsets with
      | some sizes => toJson sizes
      | none => Json.null
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("header_end", toJson headerEnd), ("alignment", toJson alignment), ("total", toJson total), ("offsets", toJson offsets)]),
      ("expected", expected)]]
  return file "gguf_layout" ["AetherVaultFormal/GgufLayout.lean"] cases

/-! ### driver_tensor_view -/

open DriverTensorView in
def tensorViewCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let start ← nextNat 16
    let count ← nextNat 5
    let bend ← nextNat 6
    let mut tensors : List T := []
    let mut at_ := 0
    for _ in [0:count] do
      let gap ← nextNat 3
      let n ← nextNat 4
      let w ← nextNat 3
      let odd ← nextNat 14
      let b := at_ + gap
      let len := if w == 0 then n * 3 else n * w
      let t : T := if odd == 0 then ⟨b, b + len + 1, n, w⟩ else if odd == 1 then ⟨b + len, b, n, w⟩
        else if odd == 2 then ⟨b - 2, b - 2 + len, n, w⟩ else ⟨b, b + len, n, w⟩
      tensors := (if bend % 2 == 0 then tensors ++ [t] else t :: tensors)
      at_ := b + len
    let slack ← nextNat 6
    let total := if bend == 0 then slack * 3 else start + at_ + slack
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("start", toJson start), ("total", toJson total),
        ("tensors", Json.arr (tensors.map (fun t => Json.arr #[toJson t.b, toJson t.e, toJson t.n, toJson t.w])).toArray)]),
      ("expected", match problem start total tensors with | some c => toJson c | none => Json.null)]]
  return file "driver_tensor_view" ["AetherVaultFormal/DriverTensorView.lean"] cases

/-! ### driver_tune, driver_cpu_plan -/

open DriverTune in
def tuneCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let count ← nextNat 5
    let mut rows : List DriverTune.C := []
    for _ in [0:count] do
      let p ← nextNat 6
      let u ← nextNat 6
      let m ← nextNat 14
      let s ← nextNat 4
      rows := rows ++ [⟨p != 0, u != 0, 100 + m, s⟩]
    let chosen : Json := match DriverTune.pick rows with
      | some c => Json.arr #[toJson (DriverTune.C.median c), toJson (DriverTune.C.spread c)]
      | none => Json.null
    let w ← nextNat 70
    let user ← nextNat 64
    let company ← nextNat 8
    let machine ← nextNat 64
    let wanted ← nextNat 3
    let u ← nextNat 3
    let co ← nextNat 3
    let opt ← nextNat 2
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("rows", Json.arr (rows.map (fun (c : DriverTune.C) => Json.arr #[toJson c.passed, toJson c.usable, toJson c.median, toJson c.spread])).toArray),
        ("clamp", toJson [w, user + 1, company * 8, machine + 1]), ("verify", Json.arr #[toJson wanted, toJson u, toJson co, toJson (opt == 1)])]),
      ("expected", Json.mkObj [("chosen", chosen), ("clamp", toJson (clamp w (user + 1) (company * 8) (machine + 1))),
        ("verify", toJson (verifyChoice wanted u co (opt == 1)))])]]
  return file "driver_tune" ["AetherVaultFormal/DriverTune.lean"] cases

open DriverCpuPlan in
def cpuPlanCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let allowed ← nextNat 40
    let quota ← nextNat 12
    let limit ← nextNat 40
    let busy ← nextNat 3
    let low ← nextNat 4
    let groupCount ← nextNat 4
    let mut groups : List (List Nat) := []
    let mut at_ := 0
    for _ in [0:groupCount] do
      let size ← nextNat 4
      groups := groups ++ [(List.range size).map (· + at_)]
      at_ := at_ + size
    let mut mine : List Nat := []
    for c in List.range (at_ + 1) do
      let k ← nextNat 3
      if k != 0 then mine := mine ++ [c]
    let big ← nextNat 5
    let onBig ← nextNat 2
    let bigOpt : Option Nat := if big < 3 then some big else none
    let mut eff : List Nat := []
    for c in List.range (at_ + 1) do
      let k ← nextNat 3
      if k == 0 then eff := eff ++ [c]
    let background ← nextNat 2
    let (a, b, c) := workers allowed quota limit (busy == 0) (low == 0)
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("workers", Json.arr #[toJson allowed, toJson quota, toJson limit, toJson (busy == 0), toJson (low == 0)]),
        ("groups", toJson groups), ("big", toJson (if big < 3 then (big : Int) else -1)), ("allowed", toJson mine), ("on_big", toJson (onBig == 1)),
        ("efficiency", toJson eff), ("background", toJson (background == 1))]),
      ("expected", Json.mkObj [("workers", toJson [a, b, c]), ("affinity", toJson (affinity groups bigOpt mine (onBig == 1))),
        ("classed", toJson (classed (affinity groups bigOpt mine (onBig == 1)) eff (background == 1)))])]]
  return file "driver_cpu_plan" ["AetherVaultFormal/DriverCpuPlan.lean"] cases

/-! ### object_codec -/

def codecCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 70
    let s ← nextNat 6
    let stride := [1, 2, 4, 3, 2, 4].getD s 2
    let mut block : List Nat := []
    for _ in [0:n] do
      let b ← nextNat 256
      block := block ++ [b]
    let codec ← nextNat 3
    let hs ← nextNat 6
    let raw ← nextNat 1000000
    let flip ← nextNat 6
    let at_ ← nextNat 14
    let value ← nextNat 256
    let len ← nextNat 20
    let good := ObjectCodec.header codec ([1, 2, 4, 3, 0, 2].getD hs 1) (raw * (if flip == 5 then 1000000007 else 1))
    let buf := if flip == 0 then good.set at_ value else if flip == 1 then good.take len else good
    let parsed : Json := match ObjectCodec.parse buf with
      | some (c, st, r) => toJson [c, st, r]
      | none => Json.null
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("block", toJson block), ("stride", toJson stride), ("header", toJson buf)]),
      ("expected", Json.mkObj [("group", toJson (ObjectCodec.group stride block)), ("parse", parsed)])]]
  return file "object_codec" ["AetherVaultFormal/ObjectCodec.lean"] cases

/-! ### driver_history -/

def refPieces : List String :=
  ["a", "A", "b", "main", "Main", "MAIN", "/", "%", ".", "..", " ", "~", "~1", "con", "CON", "com1", "x.y", ":", "*", "?", "\"", "\\",
   "<", ">", "|", "\t", "é", "nul.", "2F"]

def historyCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let count ← nextNat 5
    let mut names : List String := []
    for _ in [0:count + 1] do
      let parts ← nextNat 3
      let mut name := ""
      for _ in [0:parts + 1] do
        let p ← nextNat refPieces.length
        name := name ++ refPieces.getD p "a"
      if !names.contains name then names := names ++ [name]
    let fc ← nextNat 2
    let encoded := names.map (fun n => DriverHistory.encode n.toList)
    let fold : Char → Char := if fc == 1 then DriverHistory.lower else id
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("names", toJson names), ("fold_case", toJson (fc == 1))]),
      ("expected", Json.mkObj [("encoded", toJson (encoded.map String.ofList)),
        ("folders", toJson ((DriverHistory.folders fold encoded).map String.ofList))])]]
  return file "driver_history" ["AetherVaultFormal/DriverHistory.lean"] cases

/-! ### driver_receipt -/

def receiptCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let size ← nextNat 30
    let count ← nextNat 8
    let mut ranges : DriverReceipt.Ranges := []
    let mut steps : List (List Nat) := []
    for _ in [0:count] do
      let s ← nextNat (size + 1)
      let l ← nextNat 9
      let e := min (s + l) size
      steps := steps ++ [[s, e]]
      ranges := DriverReceipt.add ranges s e
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("size", toJson size), ("steps", toJson steps)]),
      ("expected", Json.mkObj [("ranges", toJson (ranges.map (fun r => [r.1, r.2]))),
        ("status", toJson (DriverReceipt.status ranges size))])]]
  return file "driver_receipt" ["AetherVaultFormal/DriverReceipt.lean"] cases

/-! ### driver_checkpoint -/

def checkpointCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let count ← nextNat 6
    let mut files : List DriverCheckpoint.File := []
    for i in [0:count] do
      let v ← nextNat 3
      let r ← nextNat 4
      files := files ++ [⟨i, v, r != 0⟩]
    let groupCount ← nextNat 3
    let mut groups : List (List Nat) := []
    let mut used : List Nat := []
    for _ in [0:groupCount] do
      let a ← nextNat 7
      let b ← nextNat 7
      let g := [a, b].eraseDups.filter (fun p => !used.contains p)
      if !g.isEmpty then
        groups := groups ++ [g]
        used := used ++ g
    let doneCount ← nextNat 4
    let mut done : DriverCheckpoint.Done := []
    for _ in [0:doneCount] do
      let p ← nextNat 6
      let v ← nextNat 3
      done := done ++ [(p, v)]
    let picked := (DriverCheckpoint.choose files groups done).map (·.path)
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("files", toJson (files.map (fun f => [f.path, f.version, if f.ready then 1 else 0]))),
        ("groups", toJson groups), ("done", toJson (done.map (fun d => [d.1, d.2])))]),
      ("expected", Json.mkObj [("chosen", toJson picked)])]]
  return file "driver_checkpoint" ["AetherVaultFormal/DriverCheckpoint.lean"] cases

/-! ### driver_replay -/

def replayCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let runCount ← nextNat 5
    let mut runs : List (List Nat) := []
    for _ in [0:runCount] do
      let n ← nextNat 6
      let mut run : List Nat := []
      for _ in [0:n] do
        let k ← nextNat 8
        run := run ++ [k]
      runs := runs ++ [run]
    let mut sizes : DriverReplay.Sizes := []
    for k in [0:8] do
      let there ← nextNat 4
      let n ← nextNat 9
      if there != 0 then sizes := sizes ++ [(k, n)]
    let budget ← nextNat 30
    let minRuns ← nextNat 3
    let used ← nextNat 12
    let predicted ← nextNat 12
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("runs", toJson runs), ("sizes", toJson (sizes.map (fun s => [s.1, s.2]))),
        ("budget", toJson budget), ("min_runs", toJson minRuns), ("used", toJson used), ("predicted", toJson predicted)]),
      ("expected", Json.mkObj [("out", toJson (DriverReplay.predict runs sizes budget minRuns).out),
        ("useful", toJson (DriverReplay.stillUseful used predicted))])]]
  return file "driver_replay" ["AetherVaultFormal/DriverReplay.lean"] cases

/-! ### driver_restorepoint -/

def restorePointCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let count ← nextNat 40
    let mut age := 0
    let mut points : List (Nat × Nat) := []
    for _ in [0:count] do
      let kind ← nextNat 4
      let gap ← nextNat (if kind == 0 then 200000 else if kind == 1 then 5000 else 30)
      age := age + gap
      let size ← nextNat 50
      points := points ++ [(age, size)]
    let maxPoints ← nextNat 30
    let budget ← nextNat 900
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("ages", toJson (points.map (·.1))), ("sizes", toJson (points.map (·.2))),
        ("max", toJson maxPoints), ("budget", toJson budget)]),
      ("expected", Json.mkObj [("kept", toJson (DriverRestorePoint.kept maxPoints budget points))])]]
  return file "driver_restorepoint" ["AetherVaultFormal/DriverRestorePoint.lean"] cases

/-! ### driver_safemode -/

def safeModeCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let count ← nextNat 8
    let mut state : DriverSafeMode.State := {}
    let mut now := 1000
    let mut events : List (List Nat) := []
    let mut safes : List Bool := []
    for _ in [0:count] do
      let kind ← nextNat 8
      let gap ← nextNat (if kind < 3 then 50 else 700)
      now := now + gap
      if kind == 7 then
        state := DriverSafeMode.step state .userLeaves
        events := events ++ [[1, now]]
      else
        state := DriverSafeMode.step state (.crashed now)
        events := events ++ [[0, now]]
      safes := safes ++ [state.safe]
    let part ← nextNat 9
    let alive ← nextNat 3
    let unchanged ← nextNat 12
    let mounts ← nextNat 3
    let verdict := match DriverSafeMode.watch (alive != 0) unchanged mounts with
      | .wait => "wait" | .release => "release" | .finish => "end"
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("events", toJson events), ("part", toJson part), ("alive", toJson (alive != 0)),
        ("unchanged", toJson unchanged), ("mounts", toJson mounts)]),
      ("expected", Json.mkObj [("safe", toJson safes), ("recent", toJson state.crashes),
        ("allowed", toJson (DriverSafeMode.allowed part state.safe)), ("watch", toJson verdict)])]]
  return file "driver_safemode" ["AetherVaultFormal/DriverSafeMode.lean"] cases

/-! ### driver_repair -/

def repairCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let count ← nextNat 6
    let mut sounds : List Bool := []
    for _ in [0:count] do
      let s ← nextNat 4
      sounds := sounds ++ [s == 0]
    let current ← nextNat 4
    let now ← nextNat 2000000
    let ago ← nextNat 3
    let off ← nextNat 5
    let last := now - (if ago == 0 then off else if ago == 1 then 604798 + off else 900000)
    let flags ← nextNat 8
    let enabled := flags % 2 == 0 || flags == 7
    let mains := flags < 6 || flags == 7
    let busy := flags == 4
    let found := DriverRepair.firstSound sounds
    let verdict := match DriverRepair.verdict (current == 0) found with
      | .keep => "keep" | .repaired => "repaired" | .lost => "lost"
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("candidates", toJson sounds), ("current", toJson (current == 0)), ("now", toJson now),
        ("last", toJson last), ("enabled", toJson enabled), ("mains", toJson mains), ("busy", toJson busy)]),
      ("expected", Json.mkObj [("found", toJson (match found with | some i => Int.ofNat i | none => -1)),
        ("verdict", toJson verdict), ("due", toJson (DriverRepair.due now last enabled mains busy))])]]
  return file "driver_repair" ["AetherVaultFormal/DriverRepair.lean"] cases

/-! ### driver_ring -/

def ringCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let n ← nextNat 5
    let steps ← nextNat 14
    let mut s := DriverRing.new n
    let mut ops : List Json := []
    let mut seen : List Json := []
    for i in [0:steps] do
      let kind ← nextNat 3
      if kind < 2 then
        let (t, got) := DriverRing.submit s i
        s := t
        ops := ops ++ [toJson [0, i]]
        seen := seen ++ [toJson (match got with | some b => Int.ofNat b | none => -1)]
      else
        let b ← nextNat (n + 2)
        s := DriverRing.complete s b
        ops := ops ++ [toJson [1, b]]
        seen := seen ++ [toJson (Int.ofNat 0)]
    let count ← nextNat 7
    let mut done : List Nat := []
    for _ in [0:count] do
      let x ← nextNat 8
      done := done ++ [x]
    let start ← nextNat 4
    let out := DriverRing.deliver done 10 start
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("buffers", toJson n), ("ops", toJson ops), ("done", toJson done), ("next", toJson start)]),
      ("expected", Json.mkObj [("results", toJson seen), ("free", toJson s.free),
        ("running", toJson (s.running.map (fun p => [p.1, p.2]))), ("delivered", toJson out),
        ("after", toJson (start + out.length))])]]
  return file "driver_ring" ["AetherVaultFormal/DriverRing.lean"] cases


/-! ### driver_gpubatch -/

def gpubatchCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let capacity := 1 + (← nextNat 96)
    let shift ← nextNat 4
    let align := [1, 4, 16, 7][shift]!
    let count ← nextNat 8
    let mut sizes : List Nat := []
    for _ in [0:count] do
      let kind ← nextNat 5
      let r ← nextNat 40
      sizes := sizes ++ [if kind == 0 then 0 else if kind == 1 then capacity - 1 + r % 3 else if kind == 2 then r * 6 else r]
    let out := DriverGpuBatch.pack capacity align sizes
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("sizes", toJson sizes), ("capacity", toJson capacity), ("align", toJson align)]),
      ("expected", Json.mkObj [("batches", toJson (out.map (fun b => b.map (fun x => [x.index, x.offset, x.size]))))])]]
  return file "driver_gpubatch" ["AetherVaultFormal/DriverGpuBatch.lean"] cases


/-! ### driver_swap -/

def swapModel : Gen DriverSwap.Model := do
  let count ← nextNat 5
  let mut m : DriverSwap.Model := []
  for i in [0:count + 1] do
    let skip ← nextNat 4
    let key ← nextNat 3
    if skip != 0 then m := m ++ [(i, key)]
  return m

def swapCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let old ← swapModel
    let new ← swapModel
    let mut loaded : List Nat := []
    let all ← nextNat 3
    for n in DriverSwap.load old new do
      let r ← nextNat 3
      if all == 0 || r != 0 then loaded := loaded ++ [n]
    let p ← nextNat 2
    let out := DriverSwap.outcome old new loaded (p == 1)
    let pairs := fun (m : DriverSwap.Model) => m.map (fun q => [q.1, q.2])
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("old", toJson (pairs old)), ("new", toJson (pairs new)), ("loaded", toJson loaded),
        ("inPlace", toJson (p == 1))]),
      ("expected", Json.mkObj [("load", toJson (DriverSwap.load old new)), ("free", toJson (DriverSwap.free old new)),
        ("held", toJson (pairs out.1)), ("usable", toJson out.2)])]]
  return file "driver_swap" ["AetherVaultFormal/DriverSwap.lean"] cases


/-! ### driver_save -/

def saveCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let count ← nextNat 14
    let mut s : DriverSave.State := {}
    let mut events : List Json := []
    let mut seen : List Json := []
    for _ in [0:count] do
      let k ← nextNat 8
      let (e, name) := match k with
        | 0 => (DriverSave.Event.write, "write")
        | 1 => (.write, "write")
        | 2 => (.save, "save")
        | 3 => (.save, "save")
        | 4 => (.copied, "copied")
        | 5 => (.committed, "committed")
        | 6 => (.committed, "committed")
        | _ => (.error, "error")
      s := DriverSave.step s e
      let phase := match s.phase with
        | .idle => "idle" | .copying => "copying" | .writing => "writing" | .saved => "saved" | .failed => "failed"
      events := events ++ [toJson name]
      seen := seen ++ [Json.arr #[toJson phase, toJson s.live, toJson s.captured, toJson s.stored]]
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("events", toJson events)]), ("expected", Json.mkObj [("states", toJson seen)])]]
  return file "driver_save" ["AetherVaultFormal/DriverSave.lean"] cases


/-! ### driver_share -/

def shareCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let count ← nextNat 12
    let mut s : DriverShare.State := {}
    let mut ops : List Json := []
    let mut seen : List Json := []
    for _ in [0:count] do
      let kind ← nextNat 3
      let p ← nextNat 4
      let mut ok := true
      let mut alive : List Nat := []
      if kind == 0 then
        let (t, a) := DriverShare.join s p
        s := t
        ok := a
      else if kind == 1 then s := DriverShare.leave s p
      else
        for i in [0:4] do
          let r ← nextNat 3
          if r != 0 then alive := alive ++ [i]
        s := DriverShare.reap s alive
      ops := ops ++ [Json.arr #[toJson kind, toJson p, toJson alive]]
      seen := seen ++ [Json.arr #[toJson s.users.mergeSort, toJson s.freed, toJson ok]]
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("ops", toJson ops)]), ("expected", Json.mkObj [("states", toJson seen)])]]
  return file "driver_share" ["AetherVaultFormal/DriverShare.lean"] cases


/-! ### driver_layouts -/

def layoutCases : Gen Json := do
  let names : List (List Char) := [['a'], ['b'], ['.'], ['.', '.'], [], ['x', '\\'], ['c']]
  let mut cases : List Json := []
  for _ in [0:2500] do
    let count ← nextNat 6
    let mut paths : List DriverLayout.Path := []
    let mut targets : List Json := []
    let mut places : List (DriverLayout.Path × Option DriverLayout.Path) := []
    for _ in [0:count] do
      let depth ← nextNat 3
      let mut p : DriverLayout.Path := []
      for _ in [0:depth + 1] do
        let r ← nextNat 20
        p := p ++ [names[if r < 7 then r else r % 2]!]
      if paths.contains p then pure () else
        paths := paths ++ [p]
        let kind ← nextNat 8
        let other ← nextNat 3
        let t : Option DriverLayout.Path :=
          if kind == 0 then none else if kind == 1 then some [['t'], names[other]!] else if kind == 2 then some (['m'] :: ['.', '.'] :: p)
          else some (['m'] :: p)
        places := places ++ [(p, t)]
    let place := fun p => (places.find? (fun q => q.1 == p)).bind (·.2)
    let text := fun (p : DriverLayout.Path) => "/".intercalate (p.map String.ofList)
    for q in places do
      targets := targets ++ [Json.mkObj [("path", toJson (text q.1)),
        ("target", match q.2 with | some t => toJson (text t) | none => Json.str "")]]
    let out := DriverLayout.arrange place paths []
    let shown : Json := match out with
      | some l => toJson (l.map (fun e => [text e.1, text e.2]))
      | none => Json.null
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("files", toJson targets)]), ("expected", Json.mkObj [("shown", shown)])]]
  return file "driver_layouts" ["AetherVaultFormal/DriverLayout.lean"] cases


/-! ### driver_urls -/

def urlCases : Gen Json := do
  let pieces : List (List Char) := [['a'], ['b'], ['m'], ['.'], ['.', '.'], ['/'], ['@'], ['#'], ['?'], [':'], ['%'], ['\\'], [' '],
    ['é'], ['\n'], "%2F".toList, "%40".toList, "%23".toList, "%25".toList, "%3A".toList, "%2f".toList, "%41".toList,
    "tensor=".toList, "@sha256:".toList, "av://".toList]
  let word : Nat → Gen (List Char) := fun most => do
    let n ← nextNat most
    let mut w : List Char := []
    for _ in [0:n + 1] do
      let r ← nextNat 30
      w := w ++ pieces[if r < 18 then r % 3 else r % pieces.length]!
    pure w
  let text := fun (s : List Char) => String.ofList s
  let shown : Option DriverUrl.Address → Json := fun a => match a with
    | none => Json.null
    | some ⟨target, tensor⟩ =>
      let t : String := match tensor with | some n => String.ofList n | none => ""
      match target with
      | .object d => Json.mkObj [("digest", toJson (text d)), ("tensor", toJson t)]
      | .named who ref path => Json.mkObj [("who", toJson (who.map text)), ("ref", toJson (text ref)),
          ("path", toJson (path.map text)), ("tensor", toJson t)]
  let mut cases : List Json := []
  for _ in [0:4000] do
    let kind ← nextNat 8
    let mut input : List Char := []
    if kind == 0 then
      let r ← nextNat 2
      let odd ← nextNat 5
      let d := List.replicate (if r == 0 then 64 else 63) (if odd == 0 then 'g' else 'a')
      let frag ← nextNat 3
      let extra ← word 2
      input := "av://@sha256:".toList ++ d ++ (if frag == 0 then "#tensor=".toList ++ extra else [])
    else if kind == 1 then
      input := "av://".toList ++ (← word 8)
    else
      let mut who : List (List Char) := [← word 2]
      if (← nextNat 2) == 0 then who := who ++ [← word 2]
      let ref ← word 2
      let mut path : List (List Char) := []
      for _ in [0:(← nextNat 3)] do path := path ++ [← word 2]
      let pick ← nextNat 4
      let named ← word 2
      let tensor : Option (List Char) := if pick == 0 then some named else none
      if kind < 6 then
        input := DriverUrl.render ⟨.named who ref path, tensor⟩
      else
        input := "av://".toList ++ DriverUrl.join who ++ '@' :: DriverUrl.join (ref :: path)
    let spelled : Json := match DriverUrl.parse input with
      | some a => toJson (text (DriverUrl.render a))
      | none => Json.null
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("text", toJson (text input))]),
      ("expected", Json.mkObj [("address", shown (DriverUrl.parse input)), ("spelled", spelled)])]]
  return file "driver_urls" ["AetherVaultFormal/DriverUrl.lean"] cases


/-! ### driver_guarantee -/

def guaranteeCases : Gen Json := do
  let modes : List (DriverGuarantee.Mode × String) := [(.onDemand, "on-demand"), (.strict, "strict"), (.offline, "offline"),
    (.complete, "complete")]
  let levels : List (DriverGuarantee.Level × String) := [(.stamp, "stamp"), (.session, "session"), (.always, "always")]
  let word := fun (l : DriverGuarantee.Level) => (levels.find? (fun x => x.1 == l)).map (·.2)
  let mut cases : List Json := []
  for _ in [0:2500] do
    let m ← nextNat 4
    let c ← nextNat 3
    let v ← nextNat 2
    let a ← nextNat 2
    let mode : DriverGuarantee.Mode × String := modes.getD m (.onDemand, "on-demand")
    let level : DriverGuarantee.Level × String := levels.getD c (.stamp, "stamp")
    let count ← nextNat 4
    let mut files : List (Nat × List Nat) := []
    for i in [0:count] do
      let mut pieces : List Nat := []
      for _ in [0:(← nextNat 3)] do
        let p ← nextNat 6
        pieces := pieces ++ [p]
      files := files ++ [(i, pieces)]
    let mut present : List Nat := []
    for _ in [0:(← nextNat 7)] do
      let p ← nextNat 6
      present := present ++ [p]
    let selected := files.flatMap (·.2)
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("mode", toJson mode.2), ("level", toJson level.2), ("verified", toJson (v == 1)),
        ("allowed", toJson (a == 1)), ("files", toJson (files.map (fun f => (f.1, f.2)))), ("present", toJson present)]),
      ("expected", Json.mkObj [("fetch", toJson (DriverGuarantee.mayFetch mode.1)),
        ("accepts", toJson (DriverGuarantee.acceptsCommit mode.1 (v == 1) (a == 1))),
        ("level", toJson (word (DriverGuarantee.verifyLevel mode.1 level.1))),
        ("ready", toJson (DriverGuarantee.ready mode.1 selected present)),
        ("missing", toJson (DriverGuarantee.missing files present))])]]
  return file "driver_guarantee" ["AetherVaultFormal/DriverGuarantee.lean"] cases


/-! ### driver_difftree -/

def diffTreeCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let mut a : List (Nat × Nat) := []
    let mut b : List (Nat × Nat) := []
    for p in [0:7] do
      let inA ← nextNat 3
      let h ← nextNat 4
      if inA > 0 then a := a ++ [(p, h)]
      let inB ← nextNat 3
      let same ← nextNat 2
      let other ← nextNat 4
      let g := if same == 1 then h else other
      if inB > 0 then b := b ++ [(p, g)]
    let gone := DriverDiffTree.removed a b
    let fresh := DriverDiffTree.added a b
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("before", toJson a), ("after", toJson b)]),
      ("expected", Json.mkObj [("added", toJson fresh), ("removed", toJson gone),
        ("changed", toJson (DriverDiffTree.changed a b)), ("renamed", toJson (DriverDiffTree.renames a b gone fresh))])]]
  return file "driver_difftree" ["AetherVaultFormal/DriverDiffTree.lean"] cases


/-! ### driver_provenance -/

def provenanceCases : Gen Json := do
  let word := fun (s : DriverProvenance.State) => match s with
    | .verified => "verified" | .partly => "partly verified" | .unread => "not read yet"
  let mut cases : List Json := []
  for _ in [0:2500] do
    let mut pieces : List Nat := []
    for _ in [0:(← nextNat 4)] do
      let d ← nextNat 3
      pieces := pieces ++ [d]
    let mut seen : List (Nat × Nat × Bool) := []
    for _ in [0:(← nextNat 6)] do
      let i ← nextNat 4
      let d ← nextNat 3
      let w ← nextNat 2
      seen := seen ++ [(i, d, w == 1)]
    let observations := seen.map (fun s => (⟨s.1, s.2.1, s.2.2⟩ : DriverProvenance.Seen))
    let states := (List.range pieces.length).map (fun i => word (DriverProvenance.state i (pieces.getD i 0) observations))
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("pieces", toJson pieces), ("seen", toJson (seen.map (fun s => [toJson s.1, toJson s.2.1, toJson s.2.2])))]),
      ("expected", Json.mkObj [("states", toJson states), ("all", toJson (DriverProvenance.allVerified pieces observations))])]]
  return file "driver_provenance" ["AetherVaultFormal/DriverProvenance.lean"] cases


/-! ### driver_hints -/

def hintCases : Gen Json := do
  let patterns : List (DriverHint.Pattern × Json) := [(.none, Json.null), (.sequential, toJson "sequential"), (.shard, toJson "shard"),
    (.random, toJson "random")]
  let mut cases : List Json := []
  for _ in [0:2500] do
    let k ← nextNat 4
    let chosen : DriverHint.Pattern × Json := patterns.getD k (.none, Json.null)
    let mut sizes : List Nat := []
    for _ in [0:(← nextNat 6)] do
      let s ← nextNat 9
      sizes := sizes ++ [s]
    let after ← nextNat 7
    let window ← nextNat 20
    let budget ← nextNat 24
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("pattern", chosen.2), ("sizes", toJson sizes), ("after", toJson after), ("window", toJson window),
        ("budget", toJson budget)]),
      ("expected", toJson (DriverHint.ahead chosen.1 sizes after window budget))]]
  return file "driver_hints" ["AetherVaultFormal/DriverHint.lean"] cases


/-! ### driver_agents -/

def agentCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let known ← nextNat 5
    let frozen ← nextNat 3
    let wanted ← nextNat 3
    let mut rules : List DriverAgent.Rule := []
    let mut written : List Json := []
    for _ in [0:(← nextNat 4)] do
      let allow ← nextNat 3
      let mode ← nextNat 4
      let m : Option Nat := if mode == 3 then none else some mode
      rules := rules ++ [⟨allow > 0, m⟩]
      written := written ++ [Json.arr #[toJson (decide (allow > 0)), if mode == 3 then Json.null else toJson mode]]
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("known", toJson (decide (known > 0))), ("frozen", toJson (frozen == 0)), ("wanted", toJson wanted),
        ("rules", Json.arr written.toArray)]),
      ("expected", toJson (DriverAgent.decideMode (known > 0) (frozen == 0) wanted rules))]]
  return file "driver_agents" ["AetherVaultFormal/DriverAgent.lean"] cases


/-! ### driver_archive -/

def archiveCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let size ← nextNat 40
    let count ← nextNat 5
    let ratio ← nextNat 4
    let mut extents : List DriverArchive.Extent := []
    for _ in [0:(← nextNat 6)] do
      let s ← nextNat 30
      let t ← nextNat 8
      let r ← nextNat 16
      extents := extents ++ [(s, t, r)]
    let key := fun (a b : DriverArchive.Extent) => decide (a.1 < b.1 ∨ (a.1 = b.1 ∧ (a.2.1 < b.2.1 ∨ (a.2.1 = b.2.1 ∧ a.2.2 ≤ b.2.2))))
    let sorted := extents.mergeSort key
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("size", toJson size), ("members", toJson count), ("ratio", toJson ratio),
        ("extents", Json.arr (extents.map (fun e => Json.arr #[toJson e.1, toJson e.2.1, toJson e.2.2])).toArray)]),
      ("expected", toJson (DriverArchive.accepted size count ratio sorted))]]
  return file "driver_archive" ["AetherVaultFormal/DriverArchive.lean"] cases


/-! ### driver_seal -/

def sealCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let unchanged := (← nextNat 5) != 0
    let released := (← nextNat 5) == 0
    let now ← nextNat 6
    let expires ← nextNat 8
    let mut sealed : List DriverSeal.File := []
    for _ in [0:(← nextNat 4)] do
      let p ← nextNat 4
      let h ← nextNat 2
      sealed := sealed ++ [(p, h)]
    let mut tree : List DriverSeal.File := []
    if (← nextNat 2) == 0 then
      tree := sealed.reverse
    else
      for _ in [0:(← nextNat 4)] do
        let p ← nextNat 4
        let h ← nextNat 2
        tree := tree ++ [(p, h)]
    let files := fun (l : List DriverSeal.File) => Json.arr (l.map (fun f => Json.arr #[toJson f.1, toJson f.2])).toArray
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("unchanged", toJson unchanged), ("released", toJson released), ("now", toJson now),
        ("expires", toJson expires), ("sealed", files sealed), ("tree", files tree)]),
      ("expected", toJson (DriverSeal.runnable unchanged released now expires sealed tree))]]
  return file "driver_seal" ["AetherVaultFormal/DriverSeal.lean"] cases


/-! ### driver_workload -/

def workloadCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let a := (← nextNat 2) == 1
    let b := (← nextNat 4) != 0
    let c := (← nextNat 4) != 0
    let d := (← nextNat 4) != 0
    let now ← nextNat 80
    let expires ← nextNat 60
    let k ← nextNat 5
    let kind : DriverWorkload.Kind := [DriverWorkload.Kind.other, .ref, .commit, .object, .info].getD k .other
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("flags", toJson [a, b, c, d]), ("now", toJson now), ("expires", toJson expires),
        ("kind", toJson k)]),
      ("expected", Json.mkObj [("exchange", toJson (DriverWorkload.mayExchange a b c d now expires)),
        ("request", toJson (DriverWorkload.mayRequest a kind b c d))])]]
  return file "driver_workload" ["AetherVaultFormal/DriverWorkload.lean"] cases


/-! ### driver_policy -/

def policyCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let a ← nextNat 8
    let b ← nextNat 8
    let l : Option Nat := if a == 0 then none else some a
    let c : Option Nat := if b == 0 then none else some b
    let named := (← nextNat 3) != 0
    let mut modes : List Nat := []
    for _ in [0:(← nextNat 4)] do
      modes := modes ++ [(← nextNat 4)]
    let mode ← nextNat 4
    let so := (← nextNat 2) == 1
    let s := (← nextNat 2) == 1
    let m : Option (List Nat) := if named then some modes else none
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("local", toJson l), ("company", toJson c), ("modes", toJson m), ("mode", toJson mode),
        ("signedOnly", toJson so), ("signed", toJson s)]),
      ("expected", Json.mkObj [("limit", toJson (DriverPolicy.limit l c)), ("allows", toJson (DriverPolicy.allows m mode so s))])]]
  return file "driver_policy" ["AetherVaultFormal/DriverPolicy.lean"] cases


/-! ### driver_pairing -/

def pairingCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let now ← nextNat 20
    let expires ← nextNat 20
    let used := (← nextNat 2) == 1
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("now", toJson now), ("expires", toJson expires), ("used", toJson used)]),
      ("expected", Json.mkObj [("usable", toJson (DriverPairing.usable now expires used))])]]
  return file "driver_pairing" ["AetherVaultFormal/DriverPairing.lean"] cases


/-! ### driver_peer -/

def peerCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let p := (← nextNat 2) == 1
    let r := (← nextNat 2) == 1
    let s := (← nextNat 2) == 1
    let i := (← nextNat 2) == 1
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("paired", toJson p), ("revoked", toJson r), ("shared", toJson s), ("inProject", toJson i)]),
      ("expected", Json.mkObj [("answer", toJson (DriverPeer.mayAnswer p r s i)), ("listen", toJson (DriverPeer.mayListen p r s))])]]
  return file "driver_peer" ["AetherVaultFormal/DriverPeer.lean"] cases


/-! ### driver_fabric -/

def fabricCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let count ← nextNat 6
    let mut members : List (String × Nat) := []
    for i in [0:count] do
      members := members ++ [(s!"n{i}", ← nextNat 4)]
    let copies ← nextNat 4
    let homes := (members.filter (fun m => DriverFabric.isOwner members copies m)).map (·.1)
    let silent ← nextNat 90
    let signed := (← nextNat 4) != 0
    let now ← nextNat 2000
    let issued ← nextNat 2000
    let expires := issued + (← nextNat 1200)
    let same := (← nextNat 4) != 0
    let inside := (← nextNat 4) != 0
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("members", toJson (members.map (fun m => Json.arr #[toJson m.1, toJson m.2]))),
        ("copies", toJson copies), ("silent", toJson silent), ("signed", toJson signed), ("now", toJson now),
        ("issued", toJson issued), ("expires", toJson expires), ("same", toJson same), ("inside", toJson inside)]),
      ("expected", Json.mkObj [("owners", toJson homes), ("state", toJson (DriverFabric.memberState silent)),
        ("serve", toJson (DriverFabric.mayServe signed now issued expires same inside))])]]
  return file "driver_fabric" ["AetherVaultFormal/DriverFabric.lean"] cases


/-! ### driver_writeback -/

def writebackCases : Gen Json := do
  let mut cases : List Json := []
  let names := ["a", "b", "c", "d", "e"]
  for _ in [0:2500] do
    let mut ours : List String := []
    let mut theirs : List String := []
    for n in names do
      if (← nextNat 4) == 0 then ours := ours ++ [n]
      if (← nextNat 4) == 0 then theirs := theirs ++ [n]
    let moved := (← nextNat 3) != 0
    let quiet ← nextNat 10
    let settle ← nextNat 10
    let pending ← nextNat 100
    let group ← nextNat 100
    let unsent ← nextNat 60
    let incoming ← nextNat 60
    let limit ← nextNat 100
    let state ← nextNat 3
    let event ← nextNat 3
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("moved", toJson moved), ("ours", toJson ours), ("theirs", toJson theirs),
        ("quiet", toJson quiet), ("settle", toJson settle), ("pending", toJson pending), ("group", toJson group),
        ("unsent", toJson unsent), ("incoming", toJson incoming), ("limit", toJson limit), ("state", toJson state),
        ("event", toJson event)]),
      ("expected", Json.mkObj [("decide", toJson (DriverWriteback.decideMove moved ours theirs)),
        ("due", toJson (DriverWriteback.due quiet settle pending group)),
        ("write", toJson (DriverWriteback.mayWrite unsent incoming limit)),
        ("advance", toJson (DriverWriteback.advance state event))])]]
  return file "driver_writeback" ["AetherVaultFormal/DriverWriteback.lean"] cases


/-! ### driver_lake -/

def lakeCases : Gen Json := do
  let mut cases : List Json := []
  let versions := ["a", "b", "c"]
  let folders := ["", "d/", "d.e/f/"]
  let stems := ["x", "model", "a.b", ""]
  let suffixes := ["bin", "tar", ""]
  for _ in [0:2500] do
    let pick : List String → Gen String := fun l => return l.getD (← nextNat l.length) ""
    let pinned ← pick versions
    let now ← pick versions
    let seenVersion ← pick versions
    let seen := if (← nextNat 3) == 0 then none else some seenVersion
    let currentVersion ← pick versions
    let current := if (← nextNat 3) == 0 then none else some currentVersion
    let folder ← pick folders
    let stem ← pick stems
    let suffix ← pick suffixes
    let dotted := stem != "" && (← nextNat 3) != 0
    let base := if stem == "" then "f" else stem
    let path := if dotted then folder ++ base ++ "." ++ suffix else folder ++ base
    let dotInName := !dotted && (base.splitOn ".").length > 1
    let named := if dotInName then
        let parts := base.splitOn "."
        DriverLake.conflictParts folder (".".intercalate parts.dropLast) (parts.getLastD "") "S" true
      else DriverLake.conflictParts folder base suffix "S" dotted
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("pinned", toJson pinned), ("now", toJson now), ("seen", toJson seen),
        ("current", toJson current), ("path", toJson path)]),
      ("expected", Json.mkObj [("serve", toJson (DriverLake.mayServe pinned now)),
        ("upload", toJson (DriverLake.mayUpload seen current)),
        ("record", toJson (DriverLake.recordHolds seen now)), ("conflict", toJson named)])]]
  return file "driver_lake" ["AetherVaultFormal/DriverLake.lean"] cases


/-! ### driver_kernelpath -/

def kernelCases : Gen Json := do
  let mut cases : List Json := []
  let long := String.ofList (List.replicate 255 'a')
  let parts := ["a", "bb", "", ".", "..", "x/y", "ü", "c d", long, long ++ "a", "..."]
  for _ in [0:2500] do
    let count ← nextNat 5
    let mut path : List String := []
    for _ in [0:count] do
      let index ← nextNat parts.length
      path := path ++ [parts.getD index "a"]
    let complete := (← nextNat 2) == 0
    let verified := (← nextNat 2) == 0
    let guarded := (← nextNat 2) == 0
    let writable := (← nextNat 2) == 0
    let size ← nextNat 20
    let shifted ← nextNat 30
    let offset : Int := (shifted : Int) - 4
    let length ← nextNat 25
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("path", toJson path), ("complete", toJson complete), ("verified", toJson verified),
        ("protected", toJson guarded), ("writable", toJson writable), ("size", toJson size), ("offset", toJson offset),
        ("length", toJson length)]),
      ("expected", Json.mkObj [("path", toJson (DriverKernel.pathAccepted path)),
        ("offer", toJson (DriverKernel.offer complete verified guarded writable)),
        ("read", toJson (DriverKernel.readLength size offset length))])]]
  return file "driver_kernelpath" ["AetherVaultFormal/DriverKernel.lean"] cases


/-! ### driver_fastpath -/

def fastpathCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let count ← nextNat 6
    let mut pieces : List (Nat × Nat) := []
    let mut at_ := 0
    for _ in [0:count] do
      let gap ← nextNat 6
      at_ := at_ + (if gap < 4 then 0 else gap - 3)
      let length := (← nextNat 8) + 1
      pieces := pieces ++ [(at_, length)]
      at_ := at_ + length
    let size := at_ + (← nextNat 4)
    let offset ← nextNat (size + 3)
    let length ← nextNat (size + 3)
    let writable := (← nextNat 4) == 0
    let strict := (← nextNat 4) == 0
    let always := (← nextNat 4) == 0
    let safe := (← nextNat 4) == 0
    let plain := (← nextNat 4) != 0
    let active := (← nextNat 4) != 0
    let age ← nextNat 4001
    let enabled := (← nextNat 5) != 0
    let armable := (← nextNat 4) != 0
    let allowed := (← nextNat 4) != 0
    let one := (← nextNat 4) != 0
    let cached := (← nextNat 4) != 0
    let handed := (← nextNat 5) - 3
    let others := (← nextNat 5) - 3
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("pieces", toJson (pieces.map (fun p => [p.1, p.2]))), ("size", toJson size),
        ("offset", toJson offset), ("length", toJson length), ("writable", toJson writable), ("strict", toJson strict),
        ("always", toJson always), ("safe", toJson safe), ("plain", toJson plain), ("active", toJson active),
        ("age", toJson age), ("enabled", toJson enabled), ("armable", toJson armable), ("allowed", toJson allowed),
        ("one", toJson one), ("cached", toJson cached), ("handed", toJson handed), ("others", toJson others)]),
      ("expected", Json.mkObj [
        ("steps", match DriverFastPath.covered pieces size offset length with
          | none => Json.null
          | some found => toJson (found.map (fun s => [s.1, s.2.1, s.2.2]))),
        ("arm", toJson (DriverFastPath.mayArm writable strict always safe plain active)),
        ("expired", toJson (DriverFastPath.expired age)),
        ("way", toJson (match DriverFastPath.way enabled armable allowed one cached handed others with
          | .keep => "keep" | .new => "new" | .refuse => "refuse" | .plain => "plain"))])]]
  return file "driver_fastpath" ["AetherVaultFormal/DriverFastPath.lean"] cases


/-! ### driver_lazyblocks -/

def lazyblocksCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let block := (← nextNat 5) + 1
    let limit ← nextNat 30
    let offset ← nextNat 30
    let length ← nextNat 16
    let mut present : List Nat := []
    for b in [0:40] do
      if (← nextNat 3) == 0 then present := present ++ [b]
    let held : Nat → Bool := fun b => present.contains b
    let blocks := List.range 50
    let touchedBlocks := blocks.filter (DriverLazyBlocks.isTouched offset length block)
    let fill := blocks.filter (DriverLazyBlocks.fills offset length block limit held)
    let fromBase := (List.range length).map (fun k =>
      DriverLazyBlocks.view block limit held (fun _ => true) (fun _ => false) (offset + k))
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("block", toJson block), ("limit", toJson limit), ("offset", toJson offset),
        ("length", toJson length), ("present", toJson present)]),
      ("expected", Json.mkObj [("touched", toJson touchedBlocks), ("fill", toJson fill), ("from_base", toJson fromBase),
        ("shortened", toJson (min limit offset))])]]
  return file "driver_lazyblocks" ["AetherVaultFormal/DriverLazyBlocks.lean"] cases


/-! ### driver_quiet -/

def quietCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let choice ← nextNat 3
    let mode : DriverQuiet.Mode := if choice == 0 then .auto else if choice == 1 then .on else .off
    let until_ := (← nextNat 3) * (← nextNat 200)
    let now := (← nextNat 200) + 1
    let triggered := (← nextNat 3) == 0
    let last ← nextNat 200
    let prefetch ← nextNat 100
    let memory ← nextNat 100
    let idle ← nextNat 400
    let mounts ← nextNat 3
    let out := DriverQuiet.limits (DriverQuiet.quiet mode until_ now triggered last) ⟨prefetch, memory, idle⟩ mounts
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("mode", toJson (if choice == 0 then "auto" else if choice == 1 then "on" else "off")),
        ("until", toJson until_), ("now", toJson now), ("triggered", toJson triggered), ("last", toJson last),
        ("prefetch", toJson prefetch), ("memory", toJson memory), ("idle", toJson idle), ("mounts", toJson mounts)]),
      ("expected", Json.mkObj [("seen", toJson (DriverQuiet.seen triggered now last)),
        ("quiet", toJson (DriverQuiet.quiet mode until_ now triggered last)),
        ("limits", toJson [out.prefetch, out.memory, out.idleAfter])])]]
  return file "driver_quiet" ["AetherVaultFormal/DriverQuiet.lean"] cases


/-! ### driver_refresh -/

def refreshCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let mut held : List Nat := []
    for _ in [0:(← nextNat 6)] do held := held ++ [← nextNat 9]
    let mut new : List Nat := []
    for _ in [0:(← nextNat 9)] do new := new ++ [← nextNat 9]
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("held", toJson held), ("new", toJson new)]),
      ("expected", toJson (DriverRefresh.toFetch held new))]]
  return file "driver_refresh" ["AetherVaultFormal/DriverRefresh.lean"] cases


/-! ### driver_ipcframe -/

def ipcframeCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2500] do
    let limit := (← nextNat 40) + 1
    let mut stream : List Nat := []
    if (← nextNat 3) == 0 then
      for _ in [0:(← nextNat 12)] do stream := stream ++ [← nextNat 3]
    else
      let mut payload : List Nat := []
      for _ in [0:(← nextNat 30)] do payload := payload ++ [← nextNat 128]
      let mut rest : List Nat := []
      for _ in [0:(← nextNat 6)] do rest := rest ++ [← nextNat 128]
      stream := DriverIpcFrame.encode payload ++ rest
      if (← nextNat 4) == 0 then stream := stream.take (← nextNat (stream.length + 1))
    let expected := match DriverIpcFrame.decode limit stream with
      | some (payload, rest) => Json.mkObj [("payload", toJson payload), ("rest", toJson rest)]
      | none => Json.null
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("limit", toJson limit), ("stream", toJson stream)]),
      ("expected", expected)]]
  return file "driver_ipcframe" ["AetherVaultFormal/DriverIpcFrame.lean"] cases

/-! ### driver_connections -/

open DriverConnections in
def connectionCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let size ← nextNat 400
    let piece ← nextNat 60
    let count ← nextNat 20
    let ceiling ← nextNat 20
    let before ← pick [0, 1, 99, 100, 1000, 100000]
    let rate ← pick [0, 1, 100, 104, 105, 106, 1049, 1050, 100000, 105000]
    let failed := (← nextNat 4) == 0
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("size", toJson size), ("piece", toJson piece), ("count", toJson count), ("ceiling", toJson ceiling),
        ("before", toJson before), ("rate", toJson rate), ("failed", Json.bool failed)]),
      ("expected", Json.mkObj [("ranges", Json.arr ((ranges size piece).map fun r => toJson [r.1, r.2]).toArray),
        ("start", toJson (start ceiling)), ("after", toJson (after count ceiling before rate failed))])]]
  return file "driver_connections" ["AetherVaultFormal/DriverConnections.lean"] cases

/-! ### driver_sweep -/

open DriverSweep in
def sweepCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let t ← nextNat 2
    let i ← nextNat 2
    let o ← nextNat 2
    let a ← nextNat 8
    let m ← nextNat 8
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("temporary", toJson (t == 1)), ("indexed", toJson (i == 1)), ("alive", toJson (o == 1)),
                            ("age", toJson a), ("min_age", toJson m)]),
      ("expected", Json.mkObj [("remove", toJson (remove (t == 1) (i == 1) (o == 1) a m))])]]
  return file "driver_sweep" ["AetherVaultFormal/DriverSweep.lean"] cases

/-! ### driver_concurrent, driver_progress, driver_crash -/

open DriverConcurrent in
def concurrentCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 30
    let mut s : State := init
    let mut ops : List Json := []
    for _ in [0:n] do
      let i ← nextNat 2
      let k ← nextNat 12
      let d ← nextNat 6
      -- mostly the event that carries the piece on, so that reads really meet verified pieces; else any event
      let carried : DriverServe.Event := match (s.slot i).serve.phase with
        | .missing => .fetch | .fetching => .arrive (if d == 0 then 1 - i else i) | .checking => .check
        | .ready => .evict | .failed => .retry
      let event : DriverServe.Event := match k with
        | 0 => .fetch | 1 => .arrive (if d == 0 then 1 - i else i) | 2 => .evict | 3 => .fail | _ => carried
      let x : Step := if k ≤ 5 then .net i event else if k ≤ 8 then .acquire i else if k ≤ 10 then .release i
        else if d == 0 then .unmount else .acquire i
      let name : List Json := match x with
        | .net p e =>
          let ev := match e with
            | .fetch => toJson ["fetch"] | .arrive v => Json.arr #[Json.str "arrive", toJson v] | .check => toJson ["check"]
            | .evict => toJson ["evict"] | .fail => toJson ["fail"] | .retry => toJson ["retry"]
          [Json.str "net", toJson p, ev]
        | .acquire p => [Json.str "acquire", toJson p]
        | .release p => [Json.str "release", toJson p]
        | .unmount => [Json.str "unmount", toJson i]
      ops := ops ++ [Json.arr name.toArray]
      s := step (fun p => p) s x
    let slots := [0, 1].map fun p =>
      let v := s.slot p
      let phase := match v.serve.phase with
        | .missing => "missing" | .fetching => "fetching" | .checking => "checking" | .ready => "ready" | .failed => "failed"
      Json.arr #[Json.str phase, optJ v.serve.content, toJson v.leases]
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("ops", Json.arr ops.toArray)]),
      ("expected", Json.mkObj [("slots", Json.arr slots.toArray), ("mounted", Json.bool s.mounted)])]]
  return file "driver_concurrent" ["AetherVaultFormal/DriverConcurrent.lean"] cases

open DriverProgress in
def progressCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let w ← nextNat 4
    let l ← nextNat 20
    let m ← nextNat 5
    let mut waiting : List Nat := []
    for _ in [0:m] do
      waiting := waiting ++ [← nextNat 12]
    let mut s : State := ⟨waiting, []⟩
    let n ← nextNat 14
    let mut ops : List Json := []
    for _ in [0:n] do
      let start ← randBool
      let i ← nextNat 4
      let taken := advance w l s start i
      ops := ops ++ [Json.arr #[toJson (if start then "start" else "finish"), toJson i, Json.bool taken.isSome]]
      s := taken.getD s
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("workers", toJson w), ("limit", toJson l), ("waiting", toJson waiting), ("ops", Json.arr ops.toArray)]),
      ("expected", Json.mkObj [("waiting", toJson s.waiting), ("running", toJson s.running)])]]
  return file "driver_progress" ["AetherVaultFormal/DriverProgress.lean"] cases

open DriverCrash in
def crashCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 16
    let mut r : Repo := ⟨[], [], [], []⟩
    let mut ops : List Json := []
    for _ in [0:n] do
      let k ← nextNat 4
      let o ← nextNat 4
      let p ← nextNat 4
      let need : List Nat := if p == 0 then [o] else [o, p]
      let x : Op := match k with | 0 => .put o | 1 => .move need | 2 => .download o | _ => .verify o
      ops := ops ++ [match x with
        | .put v => Json.arr #[Json.str "put", toJson v]
        | .move v => Json.arr #[Json.str "move", toJson v]
        | .download v => Json.arr #[Json.str "download", toJson v]
        | .verify v => Json.arr #[Json.str "verify", toJson v]]
      r := step r x
    cases := cases ++ [Json.mkObj [("input", Json.mkObj [("ops", Json.arr ops.toArray)]),
      ("expected", Json.mkObj [("objects", toJson r.objects), ("tip", toJson r.tip), ("checked", toJson r.checked),
                               ("parts", toJson r.partFiles)])]]
  return file "driver_crash" ["AetherVaultFormal/DriverCrash.lean"] cases

/-! ### driver_mountindex -/

open DriverMountIndex in
def mountIndexCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 12
    let mut names : List Nat := []
    let mut at_ := 0
    for _ in [0:n] do
      at_ := at_ + 1 + (← nextNat 3)
      names := names ++ [at_]
    let low ← nextNat (n + 1)
    let span ← nextNat (n - low + 1)
    let wanted ← nextNat (at_ + 2)
    let a ← nextNat 9
    let l ← nextNat 9
    let size ← nextNat 12
    let first ← nextNat 8
    let count ← nextNat 5
    let total ← nextNat 9
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("names", toJson names), ("wanted", toJson wanted), ("low", toJson low), ("high", toJson (low + span)),
                            ("at", toJson a), ("length", toJson l), ("size", toJson size), ("first", toJson first),
                            ("count", toJson count), ("total", toJson total)]),
      ("expected", Json.mkObj [("found", optJ (search (fun i => names.getD i 0) wanted low (low + span))),
                               ("inside", toJson (inside a l size)), ("children", toJson (childrenInside first count total))])]]
  return file "driver_mountindex" ["AetherVaultFormal/DriverMountIndex.lean"] cases

/-! ### driver_window -/

open DriverRangeWindow in
def windowCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 7
    let mut low := 0
    let mut done : List (Nat × Nat) := []
    for _ in [0:n] do
      low := low + (← nextNat 5)
      done := done ++ [(low, low + (← nextNat 8))]
    let hashed ← nextNat 16
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("done", toJson (done.map fun r => [r.1, r.2])), ("hashed", toJson hashed)]),
      ("expected", Json.mkObj [("reach", toJson (reach done hashed))])]]
  return file "driver_window" ["AetherVaultFormal/DriverRangeWindow.lean"] cases

/-! ### driver_handover -/

open DriverHashOnce in
def handoverCases : Gen Json := do
  let mut cases : List Json := []
  for _ in [0:2200] do
    let n ← nextNat 9
    let mut held : List Nat := []
    let mut events : List Json := []
    let mut answers : List Bool := []
    for _ in [0:n] do
      let kind ← nextNat 3
      let p ← nextNat 3
      let event := if kind == 0 then Event.arrived p true else if kind == 1 then Event.arrived p false else Event.take p
      let (next, answer) := step held event
      held := next
      events := events ++ [toJson [kind, p]]
      if kind == 2 then answers := answers ++ [answer]
    cases := cases ++ [Json.mkObj [
      ("input", Json.mkObj [("events", Json.arr events.toArray)]),
      ("expected", Json.mkObj [("taken", toJson answers), ("held", toJson (held.mergeSort))])]]
  return file "driver_handover" ["AetherVaultFormal/DriverHashOnce.lean"] cases

def all : List (String × Gen Json) :=
  [("driver_read_plan", readPlanCases), ("driver_snapshot", snapshotCases), ("driver_serve", serveCases),
   ("driver_paths", pathsCases), ("driver_lifecycle", lifecycleCases), ("driver_ipc_auth", ipcAuthCases), ("driver_config", configCases), ("driver_capability", capabilityCases),
   ("driver_retry", retryCases), ("driver_bandwidth", bandwidthCases),
   ("driver_admission", admissionCases), ("driver_coalesce", coalesceCases),
   ("driver_evict", evictCases), ("driver_grants", grantsCases), ("driver_blocks", blocksCases), ("driver_verifylevel", verifyLevelCases), ("driver_indexrebuild", indexRebuildCases), ("driver_jobexpiry", jobExpiryCases), ("driver_hotcopy", hotCopyCases), ("driver_readahead", readaheadCases), ("driver_pinned", pinnedCases), ("driver_unmount", unmountCases), ("driver_overlay", overlayCases), ("driver_journal", journalCases),
   ("gguf_layout", ggufCases), ("driver_tensor_view", tensorViewCases), ("driver_tune", tuneCases), ("driver_cpu_plan", cpuPlanCases), ("object_codec", codecCases), ("driver_history", historyCases), ("driver_receipt", receiptCases), ("driver_checkpoint", checkpointCases), ("driver_replay", replayCases), ("driver_restorepoint", restorePointCases), ("driver_safemode", safeModeCases), ("driver_repair", repairCases), ("driver_ring", ringCases), ("driver_gpubatch", gpubatchCases), ("driver_swap", swapCases), ("driver_save", saveCases), ("driver_share", shareCases), ("driver_layouts", layoutCases), ("driver_urls", urlCases), ("driver_guarantee", guaranteeCases), ("driver_difftree", diffTreeCases), ("driver_provenance", provenanceCases), ("driver_hints", hintCases), ("driver_agents", agentCases), ("driver_archive", archiveCases), ("driver_seal", sealCases), ("driver_workload", workloadCases), ("driver_policy", policyCases), ("driver_pairing", pairingCases), ("driver_peer", peerCases), ("driver_fabric", fabricCases), ("driver_writeback", writebackCases), ("driver_lake", lakeCases), ("driver_kernelpath", kernelCases), ("driver_lazyblocks", lazyblocksCases), ("driver_quiet", quietCases), ("driver_refresh", refreshCases), ("driver_ipcframe", ipcframeCases), ("driver_connections", connectionCases), ("driver_fastpath", fastpathCases), ("driver_sweep", sweepCases), ("driver_concurrent", concurrentCases), ("driver_progress", progressCases), ("driver_crash", crashCases), ("driver_mountindex", mountIndexCases),
   ("driver_segments", segmentCases), ("driver_droporder", dropOrderCases),
   ("driver_window", windowCases), ("driver_handover", handoverCases)]

end AetherVaultFormal.GenDriverCases

open AetherVaultFormal.GenDriverCases in
def main (args : List String) : IO UInt32 := do
  let outDir : System.FilePath := args.headD "cases"
  IO.FS.createDirAll outDir
  let mut seed := 20261221
  for (name, gen) in all do
    let (json, _) := gen.run seed
    IO.FS.writeFile (outDir / (s!"{name}.json")) (json.pretty 120 ++ "
")
    IO.println (s!"wrote {name}.json")
    seed := seed + 1
  return 0
