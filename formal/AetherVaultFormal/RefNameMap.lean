/-!
# `av_integrations.rules.refnames.flat_names`: two names never get the same AV name, also ignoring case
-/

namespace AetherVaultFormal.RefNameMap

/-- The first candidate (`base`, `base-2`, `base-3`, ...) whose folded form is free. -/
def pick (low : String → String) (taken candidates : List String) : Option String :=
  candidates.find? (fun c => !taken.contains (low c))

def assign (low : String → String) : List (List String) → List String → Option (List String)
  | [], _ => some []
  | candidates :: rest, taken =>
    match pick low taken candidates with
    | none => none
    | some chosen => (assign low rest (low chosen :: taken)).map (chosen :: ·)

theorem pick_free (low : String → String) (taken candidates : List String) (c : String)
    (h : pick low taken candidates = some c) : low c ∉ taken := by
  have := List.find?_some h
  simpa using this

theorem assign_distinct (low : String → String) (all : List (List String)) (taken out : List String)
    (h : assign low all taken = some out) : (out.map low).Nodup ∧ ∀ c ∈ out, low c ∉ taken := by
  induction all generalizing taken out with
  | nil =>
    simp only [assign, Option.some.injEq] at h
    subst h
    simp
  | cons candidates rest ih =>
    simp only [assign] at h
    split at h
    · exact absurd h (by simp)
    · rename_i chosen hpick
      cases htail : assign low rest (low chosen :: taken) with
      | none => simp [htail] at h
      | some tail =>
        simp only [htail, Option.map_some, Option.some.injEq] at h
        subst h
        obtain ⟨hnodup, hfree⟩ := ih (low chosen :: taken) tail htail
        refine ⟨?_, ?_⟩
        · rw [List.map_cons, List.nodup_cons]
          refine ⟨?_, hnodup⟩
          intro hin
          obtain ⟨c, hc, heq⟩ := List.mem_map.mp hin
          exact hfree c hc (heq ▸ List.mem_cons_self ..)
        · intro c hc
          rcases List.mem_cons.mp hc with rfl | hc
          · exact pick_free low taken candidates c hpick
          · exact fun hin => hfree c hc (List.mem_cons_of_mem _ hin)

def kept (c : Char) : Bool := c.isAlphanum && c.val < 128 || c = '.' || c = '_' || c = '-'

def clean (name : List Char) : List Char := name.map (fun c => if kept c then c else '-')

/-- What is left is one path component. -/
theorem clean_no_slash (name : List Char) : '/' ∉ clean name := by
  intro h
  obtain ⟨c, _, hc⟩ := List.mem_map.mp h
  split at hc
  · rename_i hk
    subst hc
    exact absurd hk (by decide)
  · exact absurd hc (by decide)

end AetherVaultFormal.RefNameMap
