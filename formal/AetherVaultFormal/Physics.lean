import Mathlib.Data.List.Basic

/-!
# `domains.physics.metrics_from_checks`: pass/fail counts
-/

namespace AetherVaultFormal.Physics

def failed (checks : List Bool) : Nat := checks.countP (fun ok => !ok)

def passed (checks : List Bool) : Nat := checks.length - failed checks

theorem failed_le_total (c : List Bool) : failed c ≤ c.length := List.countP_le_length

theorem pass_count_le_total (c : List Bool) : passed c ≤ c.length := Nat.sub_le _ _

theorem passed_add_failed (c : List Bool) : passed c + failed c = c.length := by
  have := failed_le_total c
  unfold passed; omega

theorem all_pass_iff_no_failures (c : List Bool) : failed c = 0 ↔ ∀ ok ∈ c, ok = true := by
  unfold failed
  rw [List.countP_eq_zero]
  simp

end AetherVaultFormal.Physics
