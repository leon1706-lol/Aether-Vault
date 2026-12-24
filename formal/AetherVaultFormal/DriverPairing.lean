/-!
# `av_driver.rules.pairing`: a code works once, and only before it expires
-/

namespace AetherVaultFormal.DriverPairing

def usable (now expires : Nat) (used : Bool) : Bool := !used && decide (now < expires)

theorem a_used_code_never_works (now expires : Nat) : usable now expires true = false := by
  simp [usable]

theorem an_expired_code_never_works (now expires : Nat) (used : Bool) (h : expires ≤ now) :
    usable now expires used = false := by
  simp [usable, Nat.not_lt.mpr h]

theorem once_expired_stays_expired (now later expires : Nat) (used : Bool) (hl : now ≤ later)
    (h : usable now expires used = false) (hu : used = false) : usable later expires used = false := by
  subst hu
  simp [usable] at h ⊢
  omega

example : usable 1 2 false = true := by decide

end AetherVaultFormal.DriverPairing
