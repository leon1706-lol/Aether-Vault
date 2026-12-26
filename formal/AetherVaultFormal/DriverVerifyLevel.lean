/-!
# `av_driver.rules.verifylevel`: how strictly cached bytes are re-checked

Levels 0 (stamp), 1 (session), 2 (always). The level in force is the strictest of the user's, the company's and the mount's.
Data that has just arrived is always checked, whatever the level, and so is data whose size or date changed. The one
exception to repeat checks is a file sealed by the kernel (fs-verity) whose measurement still matches, below level 2.
-/

namespace AetherVaultFormal.DriverVerifyLevel

def effective (user company mount : Nat) : Nat := max user (max company mount)

def mustVerify (level : Nat) (first checked stampSame sealed : Bool) : Bool :=
  first || decide (2 ≤ level) || (!sealed && (!stampSame || (decide (level = 1) && !checked)))

theorem effective_ge_user (u c m : Nat) : u ≤ effective u c m := by unfold effective; omega
theorem effective_ge_company (u c m : Nat) : c ≤ effective u c m := by unfold effective; omega
theorem effective_ge_mount (u c m : Nat) : m ≤ effective u c m := by unfold effective; omega

theorem effective_is_one_of (u c m : Nat) : effective u c m = u ∨ effective u c m = c ∨ effective u c m = m := by
  unfold effective; omega

theorem first_arrival_always_verified (l : Nat) (c s k : Bool) : mustVerify l true c s k = true := by simp [mustVerify]

theorem always_verifies (c s f k : Bool) : mustVerify 2 f c s k = true := by simp [mustVerify]

/-- A seal only ever spares a repeat check, never the check on arrival and never one the level `always` asks for. -/
theorem seal_spares_only_repeats (l : Nat) (f c s : Bool) (h : mustVerify l f c s true = true) : f = true ∨ 2 ≤ l := by
  cases f <;> simp [mustVerify] at h ⊢; omega

/-- A seal never adds a check. -/
theorem seal_never_adds (l : Nat) (f c s : Bool) (h : mustVerify l f c s true = true) : mustVerify l f c s false = true := by
  cases f <;> simp [mustVerify] at h ⊢; omega

/-- A stricter level never skips a check a laxer one makes. -/
theorem stricter_never_skips (a b : Nat) (hab : a ≤ b) (f c s k : Bool) (h : mustVerify a f c s k = true) : mustVerify b f c s k = true := by
  cases f <;> cases c <;> cases s <;> cases k <;> simp [mustVerify] at h ⊢ <;> first | omega | (try omega) | simp_all

example : effective 0 2 1 = 2 := by decide
example : mustVerify 1 false true true false = false := by decide
example : mustVerify 1 false false true false = true := by decide
example : mustVerify 0 false true false false = true := by decide
example : mustVerify 1 false false false true = false := by decide
example : mustVerify 2 false true true true = true := by decide

end AetherVaultFormal.DriverVerifyLevel
