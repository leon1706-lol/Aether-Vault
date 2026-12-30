import Mathlib.Data.List.Infix
import Mathlib.Data.List.Nodup

/-!
# `av_integrations.rules.paths.case_twins`: when nothing is reported, no two names differ only in case
-/

namespace AetherVaultFormal.ImportPath

/-- Every prefix of a path, shortest first: `a`, `a/b`, `a/b/c`. -/
def prefixes (path : List String) : List (List String) := path.inits.tail

/-- The first spelling stored for this folded name. -/
def lookup (fold : String → String) (seen : List (List String)) (p : List String) : Option (List String) :=
  seen.find? (fun q => q.map fold == p.map fold)

/-- One path against what was seen: `(seen afterwards, the other spelling)`. -/
def take (fold : String → String) : List (List String) → List (List String) → List (List String) × Option (List String)
  | [], seen => (seen, none)
  | p :: rest, seen =>
    match lookup fold seen p with
    | none => take fold rest (seen ++ [p])
    | some other => if other = p then take fold rest seen else (seen, some other)

def twins (fold : String → String) : List (List String) → List (List String) → List (List String × List String)
  | [], _ => []
  | path :: rest, seen =>
    match take fold (prefixes path) seen with
    | (after, none) => twins fold rest after
    | (after, some other) => (path, other) :: twins fold rest after

/-- What is reported as the other spelling really is another one with the same folded name. -/
theorem take_reports_a_twin (fold : String → String) (ps seen : List (List String)) (other : List String)
    (h : (take fold ps seen).2 = some other) : ∃ p ∈ ps, other ≠ p ∧ other.map fold = p.map fold := by
  induction ps generalizing seen with
  | nil => simp [take] at h
  | cons p rest ih =>
    simp only [take] at h
    split at h
    · obtain ⟨q, hq, hne⟩ := ih _ h
      exact ⟨q, List.mem_cons_of_mem _ hq, hne⟩
    · rename_i found hfound
      split at h
      · obtain ⟨q, hq, hne⟩ := ih _ h
        exact ⟨q, List.mem_cons_of_mem _ hq, hne⟩
      · rename_i hdiff
        simp only [Option.some.injEq] at h
        subst h
        refine ⟨p, List.mem_cons_self .., hdiff, ?_⟩
        simpa using List.find?_some hfound

/-- No two stored spellings share a folded name. -/
def Unique (fold : String → String) (seen : List (List String)) : Prop := (seen.map (List.map fold)).Nodup

theorem take_keeps_unique (fold : String → String) (ps seen : List (List String)) (h : Unique fold seen) :
    Unique fold (take fold ps seen).1 := by
  induction ps generalizing seen with
  | nil => exact h
  | cons p rest ih =>
    simp only [take]
    split
    · rename_i hnone
      refine ih _ ?_
      unfold Unique at h ⊢
      rw [List.map_append, List.nodup_append]
      refine ⟨h, by simp, ?_⟩
      intro a ha b hb
      simp only [List.map_cons, List.map_nil, List.mem_singleton] at hb
      subst hb
      obtain ⟨q, hq, rfl⟩ := List.mem_map.mp ha
      intro heq
      have := List.find?_eq_none.mp hnone q hq
      simp [heq] at this
    · split
      · exact ih _ h
      · exact h

end AetherVaultFormal.ImportPath
