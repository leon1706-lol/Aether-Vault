/-!
# `av_driver.rules.hints`: what a reading pattern may change

A hint chooses which pieces are fetched ahead. They are consecutive, never more than the budget, none for random reading,
and no more than the read-ahead window when no pattern was given. Reads are not an input, so they cannot change.
-/

namespace AetherVaultFormal.DriverHint

inductive Pattern
  | none | sequential | shard | random
  deriving DecidableEq, Repr

def limit (p : Pattern) (window budget : Nat) : Nat :=
  match p with
  | .sequential | .shard => budget
  | _ => min window budget

def take (sizes : List Nat) (room : Nat) : List Nat :=
  match sizes with
  | [] => []
  | s :: rest => if s ≤ room then s :: take rest (room - s) else []

def ahead (p : Pattern) (sizes : List Nat) (after window budget : Nat) : List Nat :=
  if p = .random then []
  else (List.range (take (sizes.drop after) (limit p window budget)).length).map (· + after)

theorem take_within (sizes : List Nat) (room : Nat) : (take sizes room).sum ≤ room := by
  induction sizes generalizing room with
  | nil => simp [take]
  | cons s rest ih =>
    simp only [take]
    split
    · have := ih (room - s); simp only [List.sum_cons]; omega
    · simp

theorem take_is_prefix (sizes : List Nat) (room : Nat) : take sizes room <+: sizes := by
  induction sizes generalizing room with
  | nil => simp [take]
  | cons s rest ih =>
    simp only [take]
    split
    · exact List.cons_prefix_cons.mpr ⟨rfl, ih (room - s)⟩
    · exact List.nil_prefix

theorem within_budget (p : Pattern) (sizes : List Nat) (window budget : Nat) :
    (take sizes (limit p window budget)).sum ≤ budget := by
  have h := take_within sizes (limit p window budget)
  have : limit p window budget ≤ budget := by cases p <;> simp [limit] <;> omega
  omega

theorem random_fetches_nothing (sizes : List Nat) (after window budget : Nat) :
    ahead .random sizes after window budget = [] := by simp [ahead]

theorem without_a_pattern_the_window_holds (sizes : List Nat) (window budget : Nat) :
    (take sizes (limit .none window budget)).sum ≤ window := by
  have h := take_within sizes (limit .none window budget)
  have : limit .none window budget ≤ window := by simp [limit]; omega
  omega

theorem only_pieces_after_the_position (p : Pattern) (sizes : List Nat) (after window budget i : Nat)
    (h : i ∈ ahead p sizes after window budget) : after ≤ i ∧ i < sizes.length := by
  unfold ahead at h
  split at h
  · simp at h
  · simp only [List.mem_map, List.mem_range] at h
    obtain ⟨k, hk, rfl⟩ := h
    have hl := (take_is_prefix (sizes.drop after) (limit p window budget)).length_le
    simp only [List.length_drop] at hl
    omega

example : ahead .sequential [4, 4, 4] 1 0 8 = [1, 2] ∧ ahead .none [4, 4, 4] 0 4 8 = [0] := by decide

end AetherVaultFormal.DriverHint
