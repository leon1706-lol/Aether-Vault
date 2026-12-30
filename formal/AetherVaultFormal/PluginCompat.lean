/-!
# `av_integrations.rules.plugins.unmet`: a range is every one of its clauses, so more clauses only narrow it
-/

namespace AetherVaultFormal.PluginCompat

inductive Op | ge | le | eq | ne | lt | gt
  deriving DecidableEq, Repr, Inhabited

abbrev Version := Nat × Nat × Nat

def below (a b : Version) : Bool :=
  decide (a.1 < b.1 ∨ (a.1 = b.1 ∧ (a.2.1 < b.2.1 ∨ (a.2.1 = b.2.1 ∧ a.2.2 < b.2.2))))

def holds (have_ : Version) : Op × Version → Bool
  | (.ge, want) => !below have_ want
  | (.le, want) => !below want have_
  | (.eq, want) => have_ == want
  | (.ne, want) => have_ != want
  | (.lt, want) => below have_ want
  | (.gt, want) => below want have_

def satisfies (have_ : Version) (clauses : List (Op × Version)) : Bool := clauses.all (holds have_)

theorem empty_range_allows_all (v : Version) : satisfies v [] = true := rfl

theorem more_clauses_only_narrow (v : Version) (a b : List (Op × Version)) (h : satisfies v (a ++ b) = true) :
    satisfies v a = true ∧ satisfies v b = true := by
  simpa [satisfies, List.all_append] using h

end AetherVaultFormal.PluginCompat
