import Mathlib.Data.List.Basic
import Mathlib.Data.Finset.Basic

/-!
# `merge.three_way_tree_merge`, `tree_is_flat`, `summarize_changes`

A tree maps a path to an optional entry (`none` = absent). Per path: ours = theirs takes that; base = ours takes
theirs; base = theirs keeps ours; anything else is a conflict and the path is left out of the merged tree.
-/

namespace AetherVaultFormal.Merge

variable {V : Type} [DecidableEq V]

/-- `none` is a conflict; `some w` is the winner (itself an optional entry). -/
def mergeAt (b o t : Option V) : Option (Option V) :=
  if o = t then some o else if b = o then some t else if b = t then some o else none

def conflictAt (b o t : Option V) : Bool := (mergeAt b o t).isNone

/-- The merged entry at a path (a conflicting path is absent from the merged tree). -/
def merged (b o t : Option V) : Option V := (mergeAt b o t).getD none

def conflicts (ps : List String) (base ours theirs : String → Option V) : List String :=
  ps.filter fun p => conflictAt (base p) (ours p) (theirs p)

def mergedTree (ps : List String) (base ours theirs : String → Option V) (p : String) : Option V :=
  if p ∈ conflicts ps base ours theirs then none else merged (base p) (ours p) (theirs p)

theorem merge_base_ours_eq_theirs (b o t : Option V) (h : b = o) : mergeAt b o t = some t := by
  subst h; unfold mergeAt; split_ifs <;> simp_all

theorem merge_same_change_no_conflict (b o : Option V) : conflictAt b o o = false := by
  simp [conflictAt, mergeAt]

theorem theirs_unchanged_keeps_ours (b o t : Option V) (h : b = t) : mergeAt b o t = some o := by
  subst h; unfold mergeAt; split_ifs <;> simp_all

theorem untouched_path_kept (b : Option V) : mergeAt b b b = some b := by simp [mergeAt]

theorem conflict_symmetric (b o t : Option V) : conflictAt b o t = conflictAt b t o := by
  unfold conflictAt mergeAt
  by_cases h1 : o = t
  · subst h1; simp
  · have h1' : ¬ t = o := fun e => h1 e.symm
    by_cases h2 : b = o <;> by_cases h3 : b = t <;> simp [h1, h1', h2, h3]

theorem merge_symmetric_without_conflict (b o t : Option V) (h : conflictAt b o t = false) :
    mergeAt b o t = mergeAt b t o := by
  unfold conflictAt mergeAt at *
  by_cases h1 : o = t
  · subst h1; simp
  · have h1' : ¬ t = o := fun e => h1 e.symm
    by_cases h2 : b = o
    · subst h2; simp [h1, h1']
    · by_cases h3 : b = t
      · subst h3; simp [h1, h1', h2]
      · simp [h1, h2, h3] at h

/-- Delete on one side and a different edit on the other is a conflict. -/
theorem delete_vs_modify_conflicts (x y : V) (h : y ≠ x) : conflictAt (some x) none (some y) = true := by
  simp [conflictAt, mergeAt, h, Ne.symm h]

theorem winner_comes_from_a_side (b o t w : Option V) (h : mergeAt b o t = some w) : w = o ∨ w = t := by
  unfold mergeAt at h
  split_ifs at h <;> simp_all

theorem result_keys_subset_union (ps : List String) (base ours theirs : String → Option V) (p : String) (x : V)
    (h : mergedTree ps base ours theirs p = some x) : base p = some x ∨ ours p = some x ∨ theirs p = some x := by
  unfold mergedTree at h
  split_ifs at h with hc
  unfold merged at h
  cases hm : mergeAt (base p) (ours p) (theirs p) with
  | none => simp [hm] at h
  | some w =>
    simp [hm] at h
    rcases winner_comes_from_a_side _ _ _ _ hm with e | e
    · right; left; rw [← e]; exact h
    · right; right; rw [← e]; exact h

theorem conflicts_are_among_paths (ps : List String) (base ours theirs : String → Option V) :
    ∀ p ∈ conflicts ps base ours theirs, p ∈ ps := by
  intro p hp
  exact (List.mem_filter.mp hp).1

theorem conflicting_path_absent (ps : List String) (base ours theirs : String → Option V) (p : String)
    (h : p ∈ conflicts ps base ours theirs) : mergedTree ps base ours theirs p = none := by
  simp [mergedTree, h]

/-- `tree_is_flat`: neither legacy key is a path. -/
def isFlat (keys : List String) : Bool := !(keys.contains "code") && !(keys.contains "artifacts")

theorem flat_iff (keys : List String) : isFlat keys = true ↔ "code" ∉ keys ∧ "artifacts" ∉ keys := by
  simp [isFlat, List.contains_iff_mem]

/-- `summarize_changes` counts over the paths of both trees. -/
def summary (ps : List String) (before after : String → Option V) : Nat × Nat × Nat :=
  (ps.countP fun p => (before p).isNone && (after p).isSome,
   ps.countP fun p => (before p).isSome && (after p).isNone,
   ps.countP fun p => (before p).isSome && (after p).isSome && before p != after p)

theorem summary_self_is_zero (ps : List String) (t : String → Option V) : summary ps t t = (0, 0, 0) := by
  unfold summary
  refine Prod.ext ?_ (Prod.ext ?_ ?_) <;> simp only [List.countP_eq_zero] <;> intro p _ <;> cases t p <;> simp

end AetherVaultFormal.Merge
