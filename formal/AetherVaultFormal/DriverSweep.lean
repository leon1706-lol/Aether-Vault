/-!
# `av_driver.rules.leftovers`: what a stopped process left in the cache store

A temporary file is removed only when its writer is gone. An object file is removed only when the index does not list it
and it is older than the window in which a writer publishes and then indexes.
-/

namespace AetherVaultFormal.DriverSweep

def remove (temporary indexed ownerAlive : Bool) (age minAge : Nat) : Bool :=
  if temporary then !ownerAlive else !indexed && decide (minAge ≤ age)

theorem indexed_never_removed (o : Bool) (a m : Nat) : remove false true o a m = false := by simp [remove]

theorem living_writer_keeps_its_file (i : Bool) (a m : Nat) : remove true i true a m = false := by simp [remove]

theorem young_object_kept (i o : Bool) (a m : Nat) (h : a < m) : remove false i o a m = false := by
  have : ¬ m ≤ a := by omega
  simp [remove, this]

theorem removed_is_safe (t i o : Bool) (a m : Nat) (h : remove t i o a m = true) :
    (t = true ∧ o = false) ∨ (t = false ∧ i = false ∧ m ≤ a) := by
  cases t
  · simp [remove] at h
    exact Or.inr ⟨rfl, h.1, h.2⟩
  · simp [remove] at h
    exact Or.inl ⟨rfl, h⟩

example : remove false false false 700 600 = true := by decide
example : remove false false false 10 600 = false := by decide
example : remove true false false 0 600 = true := by decide

end AetherVaultFormal.DriverSweep
