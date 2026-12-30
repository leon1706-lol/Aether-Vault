/-!
# `av_integrations.rules.history.order_revisions`: whatever order it returns, every parent comes before its children
and no revision twice
-/

namespace AetherVaultFormal.ImportOrder

abbrev Graph := List (Nat × List Nat)

def parentsOf (g : Graph) (i : Nat) : List Nat := (g.lookup i).getD []

/-- The order so far, newest first: each entry is new and its parents are older. -/
def Good (g : Graph) : List Nat → Prop
  | [] => True
  | x :: rest => x ∉ rest ∧ (∀ p ∈ parentsOf g x, p ∈ rest) ∧ Good g rest

/-- The depth-first walk. `path` is the chain from the start to the revision looked at; `none` is a cycle. -/
def walk (g : Graph) : Nat → List Nat → List Nat → Option (List Nat)
  | _, [], done => some done
  | 0, _ :: _, _ => none
  | fuel + 1, cur :: below, done =>
    if cur ∈ done then walk g fuel below done
    else
      match (parentsOf g cur).filter (fun p => !done.contains p) with
      | [] => walk g fuel below (cur :: done)
      | w :: _ => if w ∈ cur :: below then none else walk g fuel (w :: cur :: below) done

theorem walk_good (g : Graph) (fuel : Nat) (path done out : List Nat) (hgood : Good g done)
    (h : walk g fuel path done = some out) : Good g out := by
  induction fuel generalizing path done with
  | zero =>
    cases path with
    | nil => simp only [walk, Option.some.injEq] at h; exact h ▸ hgood
    | cons _ _ => simp [walk] at h
  | succ fuel ih =>
    cases path with
    | nil => simp only [walk, Option.some.injEq] at h; exact h ▸ hgood
    | cons cur below =>
      simp only [walk] at h
      split at h
      · exact ih below done hgood h
      · rename_i hnew
        split at h
        · rename_i hwaiting
          refine ih below (cur :: done) ⟨hnew, ?_, hgood⟩ h
          intro p hp
          have := List.filter_eq_nil_iff.mp hwaiting p hp
          simpa using this
        · split at h
          · exact absurd h (by simp)
          · exact ih _ done hgood h

/-- Every revision in turn, on top of what earlier ones brought in. -/
def walkAll (g : Graph) (fuel : Nat) : List Nat → List Nat → Option (List Nat)
  | [], done => some done
  | i :: rest, done =>
    match walk g fuel [i] done with
    | none => none
    | some next => walkAll g fuel rest next

theorem walkAll_good (g : Graph) (fuel : Nat) (ids done out : List Nat) (hgood : Good g done)
    (h : walkAll g fuel ids done = some out) : Good g out := by
  induction ids generalizing done with
  | nil => simp only [walkAll, Option.some.injEq] at h; exact h ▸ hgood
  | cons i rest ih =>
    simp only [walkAll] at h
    split at h
    · exact absurd h (by simp)
    · rename_i next hnext
      exact ih next (walk_good g fuel [i] done next hgood hnext) h

/-- Enough steps for any graph: each revision is entered once and left once, each edge looked at once. -/
def steps (g : Graph) : Nat := 4 * (g.length + (g.map (fun r => r.2.length)).sum) + 4

/-- The import order, or `none` for a cycle. -/
def order (g : Graph) : Option (List Nat) := (walkAll g (steps g) (g.map Prod.fst) []).map List.reverse

theorem order_good (g : Graph) (out : List Nat) (h : order g = some out) : Good g out.reverse := by
  unfold order at h
  cases hw : walkAll g (steps g) (g.map Prod.fst) [] with
  | none => simp [hw] at h
  | some done =>
    simp only [hw, Option.map_some, Option.some.injEq] at h
    subst h
    rw [List.reverse_reverse]
    exact walkAll_good g _ _ [] done trivial hw

theorem good_nodup (g : Graph) : ∀ done, Good g done → done.Nodup
  | [], _ => List.nodup_nil
  | _ :: rest, h => List.nodup_cons.mpr ⟨h.1, good_nodup g rest h.2.2⟩

end AetherVaultFormal.ImportOrder
