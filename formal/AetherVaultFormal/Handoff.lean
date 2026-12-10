import Mathlib.Data.List.Basic

/-!
# `handoff.upgrade_handoff`, `_validate_handoff_structural`, `_commit_parent`

A `.avh` document is modelled by which fields it carries. `upgrade` fills the v2 fields a v1 document lacks and never
overwrites one that is present (so notes are never dropped); a document already at version `2*` is returned unchanged.
-/

namespace AetherVaultFormal.Handoff

/-- `lineage` carries these keys: run id, parent run ids, code pointer. -/
structure Lineage where
  runId : Bool
  parentRunIds : Bool
  codePointer : Bool
  deriving DecidableEq

/-- `semantic_summary`: absent, null, an object, or something else. -/
inductive Summary | absent | null | object | other
  deriving DecidableEq

structure Doc where
  version : List Char          -- `avh_version` as text; empty when missing
  generatedAt : Bool
  currentBranch : Bool
  lineage : Option Lineage     -- none = absent
  notes : Option (List Nat)    -- `context_memory.notes` when a context_memory exists
  hasContext : Bool
  summary : Summary
  replayPresent : Bool
  deriving DecidableEq

def fullLineage : Lineage := ⟨true, true, true⟩

def isV2 (d : Doc) : Bool := d.version.head? == some '2'

def v2Version : List Char := ['2', '.', '0']

def upgrade (d : Doc) : Doc :=
  if isV2 d then d
  else { d with
    version := v2Version
    lineage := some (d.lineage.getD fullLineage)
    hasContext := true
    notes := some (d.notes.getD [])
    summary := if d.summary = .absent then .null else d.summary
    replayPresent := true }

/-- The structural problems, as the Python lists them (messages abbreviated to tags). -/
def problems (d : Doc) : List String :=
  (if d.version.isEmpty then ["missing avh_version"] else []) ++
  (if d.generatedAt then [] else ["missing field: generated_at"]) ++
  (if d.currentBranch then [] else ["missing field: current_branch"]) ++
  (if d.summary = .other then ["semantic_summary must be an object or null"] else []) ++
  (match d.lineage with
    | none => ["lineage missing: run_id", "lineage missing: parent_run_ids", "lineage missing: code_pointer"]
    | some l => (if l.runId then [] else ["lineage missing: run_id"]) ++
        (if l.parentRunIds then [] else ["lineage missing: parent_run_ids"]) ++
        (if l.codePointer then [] else ["lineage missing: code_pointer"]))

theorem v2_unchanged (d : Doc) (h : isV2 d = true) : upgrade d = d := by simp [upgrade, h]

theorem upgrade_is_v2 (d : Doc) : isV2 (upgrade d) = true := by
  unfold upgrade
  by_cases h : isV2 d = true
  · simp [h]
  · have h' : ¬ d.version.head? = some '2' := by simpa [isV2] using h
    simp [h', isV2, v2Version]

theorem upgrade_idempotent (d : Doc) : upgrade (upgrade d) = upgrade d := v2_unchanged _ (upgrade_is_v2 d)

/-- `notes_append_only`: an upgrade never drops or changes the notes a document already has. -/
theorem notes_preserved (d : Doc) (n : List Nat) (h : d.notes = some n) : (upgrade d).notes = some n := by
  unfold upgrade
  split_ifs <;> simp [h]

theorem existing_lineage_preserved (d : Doc) (l : Lineage) (h : d.lineage = some l) : (upgrade d).lineage = some l := by
  unfold upgrade
  split_ifs <;> simp [h]

theorem existing_summary_preserved (d : Doc) (h : d.summary ≠ .absent) : (upgrade d).summary = d.summary := by
  unfold upgrade
  split_ifs <;> simp [h]

/-- `valid_after_upgrade`: a v1 document with its basic fields and no half-written lineage upgrades to a valid one. -/
theorem valid_after_upgrade (d : Doc) (hg : d.generatedAt = true) (hb : d.currentBranch = true) (hs : d.summary ≠ .other)
    (hl : d.lineage = none ∨ d.lineage = some fullLineage) (hv : isV2 d = false) : problems (upgrade d) = [] := by
  unfold upgrade
  simp only [hv, Bool.false_eq_true, if_false]
  have hs' : (if d.summary = Summary.absent then Summary.null else d.summary) ≠ .other := by
    split_ifs with h <;> simp [hs]
  rcases hl with hl | hl <;> simp [problems, v2Version, hl, fullLineage, hg, hb, hs']

/-- `_commit_parent`: a registry `parent_hash` wins, else the first of `parents`. -/
def commitParent (parentHash : Option (List Char)) (parents : List (List Char)) : Option (List Char) :=
  match parentHash with
  | some h => if h.isEmpty then parents.head? else some h
  | none => parents.head?

theorem parent_hash_wins (h : List Char) (ps : List (List Char)) (hne : h ≠ []) : commitParent (some h) ps = some h := by
  simp [commitParent, hne]

theorem falls_back_to_first_parent (p : List Char) (ps : List (List Char)) : commitParent none (p :: ps) = some p := rfl

theorem no_parent : commitParent none [] = none := rfl

end AetherVaultFormal.Handoff
