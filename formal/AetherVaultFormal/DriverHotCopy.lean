/-!
# `av_driver.rules.hotcopy`: contiguous copies of hot files

Only the Performance profile builds them, only for a file read in full at least twice. A copy is visible only after it was fully
verified and equals the file's hash; removing it never removes the last copy of the content.
-/

namespace AetherVaultFormal.DriverHotCopy

def wanted (performance : Bool) (fullReads : Nat) : Bool := performance && decide (2 ≤ fullReads)
def visible (verified same : Bool) : Bool := verified && same
def mayRemove (others : Nat) : Bool := decide (1 ≤ others)

theorem wanted_only_in_performance (r : Nat) : wanted false r = false := by simp [wanted]
theorem wanted_needs_two_reads (p : Bool) (r : Nat) (h : wanted p r = true) : 2 ≤ r := by
  simp [wanted] at h; exact h.2
theorem visible_implies_verified (v m : Bool) (h : visible v m = true) : v = true ∧ m = true := by
  simpa [visible] using h
theorem removal_keeps_a_copy (n : Nat) (h : mayRemove n = true) : 1 ≤ n := by simpa [mayRemove] using h
theorem last_copy_stays : mayRemove 0 = false := by decide

example : wanted true 2 = true := by decide
example : wanted true 1 = false := by decide
example : visible true false = false := by decide

end AetherVaultFormal.DriverHotCopy
