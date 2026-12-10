import Mathlib.Data.List.Basic
import Mathlib.Tactic.Linarith
import Mathlib.Algebra.Order.Field.Basic
import Mathlib.Data.Rat.Defs
import Mathlib.Algebra.Order.Field.Rat

/-!
# `domains.maths.diff_inventories` and `lean_score`
-/

namespace AetherVaultFormal.LeanInventory

/-- `added` = keys only in the new inventory, `removed` = only in the old. -/
def added (old new : List Nat) : List Nat := new.filter (· ∉ old)
def removed (old new : List Nat) : List Nat := old.filter (· ∉ new)

theorem diff_self_empty (l : List Nat) : added l l = [] ∧ removed l l = [] := by
  simp [added, removed]

theorem diff_reverse_swaps (a b : List Nat) : added a b = removed b a := rfl

/-- Fraction of theorems proved; 1 when there are none. -/
def score (theorems withSorry : Nat) : ℚ :=
  if theorems = 0 then 1 else ((theorems : ℚ) - withSorry) / theorems

theorem score_bounds (t s : Nat) (h : s ≤ t) : 0 ≤ score t s ∧ score t s ≤ 1 := by
  unfold score
  by_cases ht : t = 0
  · simp [ht]
  · have hp : (0 : ℚ) < t := by exact_mod_cast Nat.pos_of_ne_zero ht
    have hs : (s : ℚ) ≤ t := by exact_mod_cast h
    simp only [ht, if_false]
    constructor
    · apply div_nonneg <;> linarith
    · rw [div_le_one₀ hp]; have : (0:ℚ) ≤ s := Nat.cast_nonneg s; linarith

theorem all_proved_scores_one (t : Nat) : score t 0 = 1 := by
  unfold score
  by_cases ht : t = 0
  · simp [ht]
  · have hp : (t : ℚ) ≠ 0 := by exact_mod_cast ht
    simp [ht, hp]

end AetherVaultFormal.LeanInventory
