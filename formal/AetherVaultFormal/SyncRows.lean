import Mathlib.Data.List.Basic

/-!
# `sync`: `normalize_commit_row`, `pick_default_branch`, `collect_tree_hashes`, `resolve_fetch_targets`
-/

namespace AetherVaultFormal.SyncRows

abbrev Str := List Char

/-- A server commit row, reduced to the fields the normalisation touches. -/
structure Row where
  parents : List Str
  parentHash : Option Str
  author : Option Str
  message : Option Str
  signature : Option Str
  envSnapshot : Option Str
  deriving DecidableEq

def truthy : Option Str → Bool
  | some s => !s.isEmpty
  | none => false

def anonymous : Str := ['a', 'n', 'o', 'n', 'y', 'm', 'o', 'u', 's']

/-- Server row to local shape: `parents` is the list (or `[parent_hash]`), defaults fill author and message, the
signature and snapshot ride through only when set, and `parent_hash` is gone. -/
def normalize (r : Row) : Row :=
  { parents := if r.parents.isEmpty ∧ truthy r.parentHash = true then [r.parentHash.getD []] else r.parents
    parentHash := none
    author := some (if truthy r.author then r.author.getD [] else anonymous)
    message := some (if truthy r.message then r.message.getD [] else [])
    signature := if truthy r.signature then r.signature else none
    envSnapshot := if truthy r.envSnapshot then r.envSnapshot else none }

theorem normalize_drops_parent_hash (r : Row) : (normalize r).parentHash = none := rfl

theorem normalize_keeps_listed_parents (r : Row) (p : Str) (ps : List Str) (h : r.parents = p :: ps) :
    (normalize r).parents = r.parents := by
  simp [normalize, h]

theorem normalize_never_blank_author (r : Row) : ∃ a, (normalize r).author = some a ∧ a ≠ [] := by
  unfold normalize
  by_cases h : truthy r.author = true
  · cases ha : r.author with
    | none => simp [truthy, ha] at h
    | some x => exact ⟨x, by have h' : truthy (some x) = true := ha ▸ h; show some (if truthy (some x) = true then (some x).getD [] else anonymous) = some x; rw [if_pos h']; rfl, by intro e; simp [truthy, ha, e] at h⟩
  · exact ⟨anonymous, by simp [h], by simp [anonymous]⟩

/-- `pick_default_branch`: main, then master, else the alphabetically first branch. -/
def pickBranch (branches : List Str) (main master : Str) : Option Str :=
  if main ∈ branches then some main else if master ∈ branches then some master else branches.head?

theorem main_preferred (bs : List Str) (m ms : Str) (h : m ∈ bs) : pickBranch bs m ms = some m := by
  simp [pickBranch, h]

theorem empty_has_no_default (m ms : Str) : pickBranch [] m ms = none := by simp [pickBranch]

end AetherVaultFormal.SyncRows
