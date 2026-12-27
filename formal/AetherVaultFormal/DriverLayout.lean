/-!
# `av_driver.rules.layouts`: a version as an AI app expects it

When a layout is shown at all, every shown file has its own place and every name stays inside the folder; otherwise nothing is
shown.
-/

namespace AetherVaultFormal.DriverLayout

abbrev Path := List (List Char)

def safe (p : Path) : Bool := p.all (fun part => part != [] && part != ['.'] && part != ['.', '.'] && !part.contains '\\')

/-- `place` is any way of choosing targets; `none` leaves a file out. -/
def arrange (place : Path → Option Path) : List Path → List (Path × Path) → Option (List (Path × Path))
  | [], out => some out
  | p :: rest, out =>
    match place p with
    | none => arrange place rest out
    | some t =>
      if safe p && safe t && !(out.map (·.1)).contains t then arrange place rest (out ++ [(t, p)])
      else none

theorem arrange_keeps (place : Path → Option Path) : ∀ (paths : List Path) (out r : List (Path × Path)),
    arrange place paths out = some r → (out.map (·.1)).Nodup → (∀ e ∈ out, safe e.1 = true ∧ safe e.2 = true) →
    (r.map (·.1)).Nodup ∧ ∀ e ∈ r, safe e.1 = true ∧ safe e.2 = true
  | [], out, r, h, hn, hs => by
    simp [arrange] at h
    subst h
    exact ⟨hn, hs⟩
  | p :: rest, out, r, h, hn, hs => by
    unfold arrange at h
    split at h
    · exact arrange_keeps place rest out r h hn hs
    · rename_i t _
      split at h
      · rename_i c
        simp only [Bool.and_eq_true, Bool.not_eq_true', List.contains_eq_mem, decide_eq_false_iff_not] at c
        refine arrange_keeps place rest _ r h ?_ ?_
        · rw [List.map_append, List.nodup_append]
          refine ⟨hn, by simp, ?_⟩
          intro a ha b hb
          simp at hb
          subst hb
          exact fun e => c.2 (e ▸ ha)
        · intro e he
          rcases List.mem_append.mp he with he | he
          · exact hs e he
          · simp at he
            subst he
            exact ⟨c.1.2, c.1.1⟩
      · simp at h

theorem shown_files_have_their_own_safe_place (place : Path → Option Path) (paths : List Path) (r : List (Path × Path))
    (h : arrange place paths [] = some r) : (r.map (·.1)).Nodup ∧ ∀ e ∈ r, safe e.1 = true ∧ safe e.2 = true :=
  arrange_keeps place paths [] r h (by simp) (by simp)

example : arrange (fun p => some (['m'] :: p)) [[['a']], [['a']]] [] = none := by decide

end AetherVaultFormal.DriverLayout
