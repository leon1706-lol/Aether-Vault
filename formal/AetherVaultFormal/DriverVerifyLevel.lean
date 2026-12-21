/-!
# `av_driver.rules.verifylevel`: how strictly cached bytes are re-checked

Levels 0 (stamp), 1 (session), 2 (always). The level in force is the strictest of the user's, the company's and the mount's.
Data that has just arrived, or whose size or date changed, is always checked, whatever the level.
-/

namespace AetherVaultFormal.DriverVerifyLevel

def effective (user company mount : Nat) : Nat := max user (max company mount)

def mustVerify (level : Nat) (first checked stampSame : Bool) : Bool :=
  first || decide (2 ≤ level) || !stampSame || (decide (level = 1) && !checked)

theorem effective_ge_user (u c m : Nat) : u ≤ effective u c m := by unfold effective; omega
theorem effective_ge_company (u c m : Nat) : c ≤ effective u c m := by unfold effective; omega
theorem effective_ge_mount (u c m : Nat) : m ≤ effective u c m := by unfold effective; omega

theorem effective_is_one_of (u c m : Nat) : effective u c m = u ∨ effective u c m = c ∨ effective u c m = m := by
  unfold effective; omega

theorem first_arrival_always_verified (l : Nat) (c s : Bool) : mustVerify l true c s = true := by simp [mustVerify]

theorem always_verifies (c s f : Bool) : mustVerify 2 f c s = true := by simp [mustVerify]

/-- A stricter level never skips a check a laxer one makes. -/
theorem stricter_never_skips (a b : Nat) (hab : a ≤ b) (f c s : Bool) (h : mustVerify a f c s = true) : mustVerify b f c s = true := by
  cases f <;> cases c <;> cases s <;> simp [mustVerify] at h ⊢ <;> first | omega | (try omega) | simp_all

example : effective 0 2 1 = 2 := by decide
example : mustVerify 1 false true true = false := by decide
example : mustVerify 1 false false true = true := by decide
example : mustVerify 0 false true false = true := by decide
example : mustVerify 1 false true false = true := by decide

end AetherVaultFormal.DriverVerifyLevel
