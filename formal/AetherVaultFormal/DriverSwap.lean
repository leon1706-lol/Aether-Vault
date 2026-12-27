/-!
# `av_driver.rules.swap`: switching the version on the graphics card

A complete switch leaves exactly the new version. A failed one beside the old tensors leaves exactly the old version. Whatever
counts as usable is one of the two, never a mix, and unchanged tensors are not loaded again.
-/

namespace AetherVaultFormal.DriverSwap

abbrev Model := List (Nat × Nat)

def get (m : Model) (n : Nat) : Option Nat := (m.find? (fun p => p.1 == n)).map (·.2)

def load (old new : Model) : List Nat := (new.filter (fun p => get old p.1 != some p.2)).map (·.1)

def free (old new : Model) : List Nat := (old.filter (fun p => get new p.1 != some p.2)).map (·.1)

def held (old new : Model) (loaded : List Nat) : Model :=
  old.filter (fun p => !(free old new).contains p.1) ++
    new.filter (fun p => (load old new).contains p.1 && loaded.contains p.1)

def complete (old new : Model) (loaded : List Nat) : Bool := (load old new).all (fun n => loaded.contains n)

def outcome (old new : Model) (loaded : List Nat) (inPlace : Bool) : Model × Bool :=
  if complete old new loaded then (new, true)
  else if !inPlace then (old, true)
  else (held old new loaded, false)

theorem complete_switch_gives_the_new_version (old new : Model) (loaded : List Nat) (p : Bool)
    (h : complete old new loaded = true) : outcome old new loaded p = (new, true) := by
  simp [outcome, h]

theorem failure_beside_the_old_changes_nothing (old new : Model) (loaded : List Nat)
    (h : complete old new loaded = false) : outcome old new loaded false = (old, true) := by
  simp [outcome, h]

theorem usable_is_never_a_mix (old new : Model) (loaded : List Nat) (p : Bool)
    (h : (outcome old new loaded p).2 = true) :
    (outcome old new loaded p).1 = new ∨ (outcome old new loaded p).1 = old := by
  unfold outcome at h ⊢
  by_cases c : complete old new loaded
  · simp [c]
  · cases p
    · simp [c]
    · simp [c] at h

theorem unchanged_tensors_are_not_loaded (old new : Model) (n k : Nat) (hn : (n, k) ∈ new)
    (unique : ∀ q ∈ new, q.1 = n → q.2 = k) (same : get old n = some k) : n ∉ load old new := by
  intro h
  simp only [load, List.mem_map, List.mem_filter] at h
  obtain ⟨q, ⟨hq, hne⟩, rfl⟩ := h
  rw [unique q hq rfl, same] at hne
  simp at hne

example : outcome [(1, 10), (2, 20)] [(1, 10), (2, 21)] [] true = ([(1, 10)], false) := by decide
example : outcome [(1, 10), (2, 20)] [(1, 10), (2, 21)] [2] true = ([(1, 10), (2, 21)], true) := by decide

end AetherVaultFormal.DriverSwap
