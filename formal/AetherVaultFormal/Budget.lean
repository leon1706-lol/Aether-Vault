import Mathlib.Data.Rat.Defs
import Mathlib.Algebra.Order.Field.Rat

/-!
# `budget_rules.exceeded_dims`: a dimension is exceeded only when usage is strictly above its limit
-/

namespace AetherVaultFormal.Budget

def exceeded (used : ℚ) : Option ℚ → Bool
  | none => false
  | some limit => decide (used > limit)

def dims (c : ℚ) (cl : Option ℚ) (s : ℚ) (sl : Option ℚ) (t : ℚ) (tl : Option ℚ) : List String :=
  (if exceeded c cl then ["compute_seconds"] else []) ++ (if exceeded s sl then ["storage_bytes"] else []) ++
    (if exceeded t tl then ["steps"] else [])

theorem exceeded_iff_over_limit (u l : ℚ) : exceeded u (some l) = true ↔ l < u := by simp [exceeded]

theorem none_limit_never_exceeded (u : ℚ) : exceeded u none = false := rfl

theorem at_limit_not_exceeded (l : ℚ) : exceeded l (some l) = false := by simp [exceeded]

theorem exceeded_mono_consumption (u v : ℚ) (o : Option ℚ) (h : u ≤ v) (hu : exceeded u o = true) :
    exceeded v o = true := by
  cases o with
  | none => simp [exceeded] at hu
  | some l =>
    simp [exceeded] at hu ⊢
    exact lt_of_lt_of_le hu h

theorem no_limits_no_dims (c s t : ℚ) : dims c none s none t none = [] := by simp [dims, exceeded]

theorem dims_length_le_three (c s t : ℚ) (a b d : Option ℚ) : (dims c a s b t d).length ≤ 3 := by
  unfold dims
  split_ifs <;> simp

end AetherVaultFormal.Budget
