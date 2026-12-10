import Mathlib.Data.List.Basic

/-!
# `review_gate.review_decision`: an approval is needed and no critique may stay open
-/

namespace AetherVaultFormal.ReviewGate

/-- Decisions are `true` for `approve`, `false` for anything else. -/
def allowed (decisions : List Bool) (openCritiques : Nat) : Bool :=
  decisions.any id && decide (openCritiques = 0)

theorem open_critique_blocks (d : List Bool) (n : Nat) (h : 0 < n) : allowed d n = false := by
  simp [allowed]
  omega

theorem approvals_needed (n : Nat) : allowed [] n = false := by simp [allowed]

theorem no_approve_blocks (d : List Bool) (n : Nat) (h : d.any id = false) : allowed d n = false := by
  simp [allowed, h]

/-- A waived or resolved critique is not open, so it no longer counts. -/
theorem waived_critique_not_blocking (d : List Bool) (h : d.any id = true) : allowed d 0 = true := by
  simp [allowed, h]

theorem mono_approvals (d : List Bool) (n : Nat) (h : allowed d n = true) : allowed (true :: d) n = true := by
  simp [allowed] at h ⊢
  exact h.2

theorem allowed_iff (d : List Bool) (n : Nat) : allowed d n = true ↔ d.any id = true ∧ n = 0 := by
  simp [allowed]

end AetherVaultFormal.ReviewGate
