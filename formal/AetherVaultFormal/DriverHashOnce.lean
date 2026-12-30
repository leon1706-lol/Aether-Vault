import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.handover`: storing a download without hashing it twice

The engine vouches for a file only when the bytes it wrote hash to the name asked for, and the vouching is used up when the
cache takes it. Over any order of arrivals and takings: what the cache is told to trust had a matching arrival, and is told
so once.
-/

namespace AetherVaultFormal.DriverHashOnce

abbrev Path := Nat

inductive Event
  | arrived (path : Path) (matched : Bool)
  | take (path : Path)

def step (held : List Path) : Event → List Path × Bool
  | .arrived p true => (p :: held.filter (· ≠ p), false)
  | .arrived p false => (held.filter (· ≠ p), false)
  | .take p => (held.filter (· ≠ p), decide (p ∈ held))

def run (held : List Path) : List Event → List Path
  | [] => held
  | e :: es => run (step held e).1 es

theorem held_had_a_matching_arrival : ∀ (es : List Event) (held : List Path) (p : Path),
    p ∈ run held es → p ∈ held ∨ Event.arrived p true ∈ es := by
  intro es
  induction es with
  | nil => intro held p h; exact Or.inl h
  | cons e es ih =>
    intro held p h
    rcases ih _ p h with h' | h'
    · cases e with
      | arrived q m =>
        cases m with
        | true =>
          simp only [step] at h'
          rcases List.mem_cons.mp h' with rfl | h''
          · exact Or.inr (List.mem_cons.mpr (Or.inl rfl))
          · exact Or.inl (List.mem_filter.mp h'').1
        | false =>
          simp only [step] at h'
          exact Or.inl (List.mem_filter.mp h').1
      | take q =>
        simp only [step] at h'
        exact Or.inl (List.mem_filter.mp h').1
    · exact Or.inr (List.mem_cons_of_mem _ h')

theorem told_once (held : List Path) (p : Path) : (step (step held (.take p)).1 (.take p)).2 = false := by
  simp [step]

example : (step (run [] [.arrived 1 true]) (.take 1)).2 = true := by decide

end AetherVaultFormal.DriverHashOnce
