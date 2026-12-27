/-!
# `av_driver.rules.readahead`: how far ahead a mount reads

None when switched off, under memory pressure, or before two reads in a row; afterwards as many bytes as the run has read, never
more than the budget.
-/

namespace AetherVaultFormal.DriverReadahead

def window (enabled pressure : Bool) (runReads runBytes budget : Nat) : Nat :=
  if !enabled || pressure || decide (runReads < 2) then 0 else min budget runBytes

theorem within_budget (e p : Bool) (r b n : Nat) : window e p r b n ≤ n := by
  unfold window; split <;> omega

theorem off_is_zero (p : Bool) (r b n : Nat) : window false p r b n = 0 := by simp [window]
theorem pressure_is_zero (e : Bool) (r b n : Nat) : window e true r b n = 0 := by simp [window]
theorem short_run_is_zero (e p : Bool) (r b n : Nat) (h : r < 2) : window e p r b n = 0 := by simp [window, h]

theorem monotone_in_run (e p : Bool) (r1 r2 b1 b2 n : Nat) (hr : r1 ≤ r2) (hb : b1 ≤ b2) :
    window e p r1 b1 n ≤ window e p r2 b2 n := by
  cases e <;> cases p <;> simp [window] <;> by_cases h1 : r1 < 2 <;> by_cases h2 : r2 < 2 <;> simp [h1, h2] <;> omega

example : window true false 3 4096 1000 = 1000 := by decide
example : window true false 1 4096 1000 = 0 := by decide

end AetherVaultFormal.DriverReadahead
