/-!
# `av_integrations.rules.organisation.window_open`: a window over midnight is exactly the rest of the day
-/

namespace AetherVaultFormal.MigrationWindow

def windowOpen (start stop : Option Nat) (minute : Nat) : Bool :=
  match start, stop with
  | some s, some e => if s ≤ e then decide (s ≤ minute ∧ minute < e) else decide (s ≤ minute ∨ minute < e)
  | _, _ => true

theorem no_window_is_always_open (m : Nat) : windowOpen none none m = true := rfl

theorem reversed_is_the_complement (a b m : Nat) (differ : a ≠ b) :
    windowOpen (some a) (some b) m = !windowOpen (some b) (some a) m := by
  unfold windowOpen
  by_cases h : a ≤ b
  · have h' : ¬ b ≤ a := by omega
    simp only [h, h', if_true, if_false]
    rw [Bool.eq_iff_iff]
    simp
    omega
  · have h' : b ≤ a := by omega
    simp only [h, h', if_true, if_false]
    rw [Bool.eq_iff_iff]
    simp
    omega

end AetherVaultFormal.MigrationWindow
