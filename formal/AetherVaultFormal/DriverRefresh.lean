import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.refresh`: a refreshed mount fetches exactly what differs

Pieces are named by their digest. What is already held is not fetched again, and held plus fetched covers the new version.
-/

namespace AetherVaultFormal.DriverRefresh

/-- The new digests that are not held, each once, in the order of the new version. -/
def toFetch (held : List Nat) : List Nat → List Nat
  | [] => []
  | d :: rest => if d ∈ held then toFetch held rest else d :: toFetch (d :: held) rest

theorem fetched_are_new_and_wanted (new : List Nat) : ∀ held, ∀ d ∈ toFetch held new, d ∈ new ∧ d ∉ held := by
  induction new with
  | nil => intro held d h; simp [toFetch] at h
  | cons x rest ih =>
    intro held d h
    simp only [toFetch] at h
    split at h
    · have r := ih held d h
      exact ⟨List.mem_cons_of_mem _ r.1, r.2⟩
    · rename_i fresh
      rcases List.mem_cons.mp h with same | h
      · subst same
        exact ⟨List.mem_cons_self .., fresh⟩
      · have r := ih (x :: held) d h
        exact ⟨List.mem_cons_of_mem _ r.1, fun m => r.2 (List.mem_cons_of_mem _ m)⟩

/-- Afterwards every piece of the new version is there, as after a fresh mount. -/
theorem nothing_is_missing (new : List Nat) : ∀ held, ∀ d ∈ new, d ∈ held ∨ d ∈ toFetch held new := by
  induction new with
  | nil => intro held d h; simp at h
  | cons x rest ih =>
    intro held d h
    simp only [toFetch]
    split
    · rename_i have_it
      rcases List.mem_cons.mp h with same | h
      · exact Or.inl (same ▸ have_it)
      · exact ih held d h
    · rcases List.mem_cons.mp h with same | h
      · exact Or.inr (same ▸ List.mem_cons_self ..)
      · rcases ih (x :: held) d h with m | m
        · rcases List.mem_cons.mp m with same | m
          · exact Or.inr (same ▸ List.mem_cons_self ..)
          · exact Or.inl m
        · exact Or.inr (List.mem_cons_of_mem _ m)

theorem fetched_once (new : List Nat) : ∀ held, (toFetch held new).Nodup := by
  induction new with
  | nil => intro held; simp [toFetch]
  | cons x rest ih =>
    intro held
    simp only [toFetch]
    split
    · exact ih held
    · refine List.nodup_cons.mpr ⟨?_, ih _⟩
      intro m
      exact (fetched_are_new_and_wanted rest (x :: held) x m).2 (List.mem_cons_self ..)

example : toFetch [1] [1, 2, 2] = [2] := by decide

end AetherVaultFormal.DriverRefresh
