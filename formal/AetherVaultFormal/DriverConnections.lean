import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.connections`: parallel ranges of a large object

The ranges cover the object exactly, each byte once and in order. The number of requests at once stays between one and the
ceiling, is halved after an error, and grows only while the measured rate rises by 5 per cent.
-/

namespace AetherVaultFormal.DriverConnections

def go (size piece : Nat) : Nat → Nat → List (Nat × Nat)
  | _, 0 => []
  | low, f + 1 => if low < size then (low, min (low + piece) size) :: go size piece (low + piece) f else []

def ranges (size piece : Nat) : List (Nat × Nat) := if piece = 0 then [] else go size piece 0 size

def bytes (r : Nat × Nat) : List Nat := List.range' r.1 (r.2 - r.1)

theorem go_covers (size piece : Nat) (hp : 0 < piece) :
    ∀ f low, size - low ≤ f → (go size piece low f).flatMap bytes = List.range' low (size - low) := by
  intro f
  induction f with
  | zero =>
    intro low h
    have h0 : size - low = 0 := by omega
    simp [go, h0]
  | succ f ih =>
    intro low h
    unfold go
    split
    · rename_i hlt
      have rest := ih (low + piece) (by omega)
      simp only [List.flatMap_cons, rest, bytes]
      by_cases hle : low + piece ≤ size
      · rw [Nat.min_eq_left hle]
        have h1 : low + piece - low = piece := by omega
        have h2 : size - low = piece + (size - (low + piece)) := by omega
        rw [h1, h2, ← List.range'_append_1]
      · have h1 : min (low + piece) size = size := by omega
        have h2 : size - (low + piece) = 0 := by omega
        simp [h1, h2]
    · have h0 : size - low = 0 := by omega
      simp [h0]

theorem ranges_cover (size piece : Nat) (hp : 0 < piece) : (ranges size piece).flatMap bytes = List.range' 0 size := by
  have h : piece ≠ 0 := by omega
  simpa [ranges, h] using go_covers size piece hp size 0 (by omega)

def start (ceiling : Nat) : Nat := max 1 (min 4 ceiling)

def after (count ceiling before rate : Nat) (failed : Bool) : Nat :=
  if failed then max 1 (count / 2)
  else if before = 0 ∨ rate * 100 ≥ before * 105 then max 1 (min (count + 1) ceiling)
  else max 1 (min count ceiling)

theorem start_bounds (ceiling : Nat) : 1 ≤ start ceiling ∧ start ceiling ≤ max 1 ceiling := by
  unfold start; omega

theorem after_bounds (count ceiling before rate : Nat) (failed : Bool) (h : count ≤ max 1 ceiling) :
    1 ≤ after count ceiling before rate failed ∧ after count ceiling before rate failed ≤ max 1 ceiling := by
  unfold after
  split
  · omega
  · split <;> omega

theorem failure_halves (count ceiling before rate : Nat) : after count ceiling before rate true = max 1 (count / 2) := by
  simp [after]

theorem grows_only_with_a_gain (count ceiling before rate : Nat) (failed : Bool) (hc : 1 ≤ count)
    (h : count < after count ceiling before rate failed) : failed = false ∧ (before = 0 ∨ before * 105 ≤ rate * 100) := by
  unfold after at h
  cases failed
  · refine ⟨rfl, ?_⟩
    simp only [Bool.false_eq_true, if_false] at h
    split at h
    · rename_i gain; exact gain
    · omega
  · simp at h; omega

example : ranges 10 4 = [(0, 4), (4, 8), (8, 10)] := by decide

end AetherVaultFormal.DriverConnections
