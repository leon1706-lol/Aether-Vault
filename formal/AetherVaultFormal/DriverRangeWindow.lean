import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.window`: hashing a file that arrives in parallel ranges

The ranges come sorted by their start. `reach` says how far the hash may go from where it is. It never moves back, and every
byte it lets the hash take lies in a range that has arrived, so no byte that is still missing is ever hashed.
-/

namespace AetherVaultFormal.DriverRangeWindow

def reach : List (Nat × Nat) → Nat → Nat
  | [], hashed => hashed
  | r :: rest, hashed => if r.1 ≤ hashed then reach rest (max hashed r.2) else hashed

theorem never_back : ∀ (l : List (Nat × Nat)) (hashed : Nat), hashed ≤ reach l hashed := by
  intro l
  induction l with
  | nil => intro hashed; simp [reach]
  | cons r rest ih =>
    intro hashed
    unfold reach
    split
    · exact Nat.le_trans (Nat.le_max_left _ _) (ih _)
    · exact Nat.le_refl _

theorem only_arrived : ∀ (l : List (Nat × Nat)) (hashed byte : Nat), hashed ≤ byte → byte < reach l hashed →
    ∃ r ∈ l, r.1 ≤ byte ∧ byte < r.2 := by
  intro l
  induction l with
  | nil => intro hashed byte h1 h2; simp [reach] at h2; omega
  | cons r rest ih =>
    intro hashed byte h1 h2
    unfold reach at h2
    split at h2
    · rename_i hr
      by_cases hb : byte < max hashed r.2
      · exact ⟨r, List.mem_cons.mpr (Or.inl rfl), by omega, by omega⟩
      · obtain ⟨s, hs, h3, h4⟩ := ih (max hashed r.2) byte (by omega) h2
        exact ⟨s, List.mem_cons_of_mem _ hs, h3, h4⟩
    · omega

example : reach [(0, 4), (4, 8), (12, 16)] 0 = 8 := by decide

end AetherVaultFormal.DriverRangeWindow
