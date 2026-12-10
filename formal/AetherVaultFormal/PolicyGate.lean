import Mathlib.Data.Rat.Defs
import Mathlib.Algebra.Order.Field.Rat

/-!
# `policy_gate.evaluate`: a promotion is allowed only on an explicit passing comparison

Model: a rule has an operator, an optional baseline value or threshold, and the candidate's metric (all rationals;
`none` is a missing metric). Any missing input denies.
-/

namespace AetherVaultFormal.PolicyGate

inductive Op | lt | le | gt | ge
  deriving DecidableEq

def Op.holds : Op → ℚ → ℚ → Bool
  | .lt, a, b => decide (a < b)
  | .le, a, b => decide (a ≤ b)
  | .gt, a, b => decide (a > b)
  | .ge, a, b => decide (a ≥ b)

/-- `baseline` is `some (Option ℚ)` when the policy names a baseline ref (inner `none` = ref lacks the metric). -/
def evaluate (op : Op) (cand : Option ℚ) (baseline : Option (Option ℚ)) (threshold : Option ℚ) : Bool :=
  match cand with
  | none => false
  | some c =>
    match baseline with
    | some none => false
    | some (some b) => op.holds c b
    | none =>
      match threshold with
      | none => false
      | some t => op.holds c t

theorem deny_when_metric_missing (op : Op) (b : Option (Option ℚ)) (t : Option ℚ) :
    evaluate op none b t = false := rfl

theorem deny_without_baseline_or_threshold (op : Op) (c : ℚ) : evaluate op (some c) none none = false := rfl

theorem baseline_missing_denies (op : Op) (c : ℚ) (t : Option ℚ) : evaluate op (some c) (some none) t = false := rfl

theorem baseline_compare (op : Op) (c b : ℚ) (t : Option ℚ) :
    evaluate op (some c) (some (some b)) t = op.holds c b := rfl

theorem threshold_compare (op : Op) (c t : ℚ) : evaluate op (some c) none (some t) = op.holds c t := rfl

theorem op_semantics_lt (a b : ℚ) : Op.holds .lt a b = true ↔ a < b := by simp [Op.holds]
theorem op_semantics_le (a b : ℚ) : Op.holds .le a b = true ↔ a ≤ b := by simp [Op.holds]
theorem op_semantics_gt (a b : ℚ) : Op.holds .gt a b = true ↔ a > b := by simp [Op.holds]
theorem op_semantics_ge (a b : ℚ) : Op.holds .ge a b = true ↔ a ≥ b := by simp [Op.holds]

/-- The boundary: equality passes `<=`/`>=` and fails `<`/`>`. -/
theorem boundary (a : ℚ) :
    Op.holds .lt a a = false ∧ Op.holds .gt a a = false ∧ Op.holds .le a a = true ∧ Op.holds .ge a a = true := by
  simp [Op.holds]

end AetherVaultFormal.PolicyGate
