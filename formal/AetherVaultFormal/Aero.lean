import Mathlib.Data.Rat.Defs
import Mathlib.Algebra.Order.Field.Rat
import Mathlib.Tactic.FieldSimp
import Mathlib.Tactic.Ring
import Mathlib.Tactic.Positivity

/-!
# `domains.aero.nondim` algebra (speed of sound taken as an input: its square root is transcendental)
-/

namespace AetherVaultFormal.Aero

def reynolds (rho v len mu : ℚ) : ℚ := rho * v * len / mu
def mach (v a : ℚ) : ℚ := v / a
def dynPressure (rho v : ℚ) : ℚ := rho * v ^ 2 / 2
def knudsen (lambda len : ℚ) : ℚ := lambda / len

/-- Trading velocity for length at fixed product leaves Reynolds unchanged. -/
theorem nondim_scale_invariant (rho v len mu k : ℚ) (hk : k ≠ 0) :
    reynolds rho (k * v) (len / k) mu = reynolds rho v len mu := by
  unfold reynolds
  field_simp

theorem mach_linear (v a k : ℚ) : mach (k * v) a = k * mach v a := by
  unfold mach; ring

theorem dyn_pressure_nonneg (rho v : ℚ) (h : 0 ≤ rho) : 0 ≤ dynPressure rho v := by
  unfold dynPressure
  have : 0 ≤ v ^ 2 := sq_nonneg v
  positivity

theorem reynolds_pos (rho v len mu : ℚ) (h1 : 0 < rho) (h2 : 0 < v) (h3 : 0 < len) (h4 : 0 < mu) : 0 < reynolds rho v len mu := by
  unfold reynolds; positivity

theorem knudsen_scale (lambda len k : ℚ) (hk : k ≠ 0) : knudsen (k * lambda) (k * len) = knudsen lambda len := by
  unfold knudsen; field_simp

end AetherVaultFormal.Aero
