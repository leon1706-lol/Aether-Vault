import Mathlib.Analysis.SpecialFunctions.Pow.Real
import Mathlib.Tactic.FieldSimp
import Mathlib.Tactic.Positivity
import Mathlib.Tactic.Linarith

/-!
# Headline numeric theorems restated over ℝ

The models elsewhere run over ℚ so that `GenCases` can compute them exactly; the statements below hold over the reals,
which is what the floating-point Python approximates.
-/

namespace AetherVaultFormal.Real

noncomputable def reynolds (rho v len mu : ℝ) : ℝ := rho * v * len / mu
noncomputable def mach (v a : ℝ) : ℝ := v / a

theorem nondim_scale_invariant (rho v len mu k : ℝ) (hk : k ≠ 0) :
    reynolds rho (k * v) (len / k) mu = reynolds rho v len mu := by
  unfold reynolds; field_simp

theorem mach_linear (v a k : ℝ) : mach (k * v) a = k * mach v a := by
  unfold mach; ring

theorem mach_of_sound_speed (v a : ℝ) (ha : 0 < a) (hv : 0 ≤ v) : 0 ≤ mach v a := by
  unfold mach; positivity

/-- Speed of sound `sqrt(gamma R T)` is increasing in temperature, so Mach falls as the air warms. -/
theorem sound_speed_mono (g r t t' : ℝ) (hg : 0 ≤ g) (hr : 0 ≤ r) (h : t ≤ t') :
    Real.sqrt (g * r * t) ≤ Real.sqrt (g * r * t') := by
  apply Real.sqrt_le_sqrt
  have : 0 ≤ g * r := mul_nonneg hg hr
  nlinarith

end AetherVaultFormal.Real
