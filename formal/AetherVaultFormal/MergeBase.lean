import Mathlib.Data.List.Basic

/-!
# `merge.find_merge_base`: the base is a common ancestor

Commits are numbers; `parents` gives each commit's parent list. `Anc parents x y` says `y` is an ancestor of `x`
(reflexive). `ancWalk` collects all of ours' ancestors; `findBase` walks theirs breadth-first and returns the first
commit that is in that set.
-/

namespace AetherVaultFormal.MergeBase

variable (parents : Nat → List Nat)

inductive Anc : Nat → Nat → Prop
  | refl (x : Nat) : Anc x x
  | step (x p y : Nat) : p ∈ parents x → Anc p y → Anc x y

/-- Ours' ancestors: depth-first with a visited list, `fuel` bounding the steps. -/
def ancWalk : Nat → List Nat → List Nat → List Nat
  | 0, _, seen => seen
  | _ + 1, [], seen => seen
  | f + 1, h :: st, seen => if h ∈ seen then ancWalk f st seen else ancWalk f (parents h ++ st) (h :: seen)

/-- The BFS over theirs: first commit (in visit order) that lies in `ours`. -/
def findBase (ours : List Nat) : Nat → List Nat → List Nat → Option Nat
  | 0, _, _ => none
  | _ + 1, [], _ => none
  | f + 1, h :: q, vis =>
    if h ∈ vis then findBase ours f q vis
    else if h ∈ ours then some h
    else findBase ours f (q ++ parents h) (h :: vis)

def mergeBase (fuel : Nat) (o t : Nat) : Option Nat := findBase parents (ancWalk parents fuel [o] []) fuel [t] []

theorem ancWalk_sound (f : Nat) : ∀ (st seen : List Nat) (x : Nat), x ∈ ancWalk parents f st seen →
    x ∈ seen ∨ ∃ s ∈ st, Anc parents s x := by
  induction f with
  | zero => intro st seen x h; simp [ancWalk] at h; exact Or.inl h
  | succ f ih =>
    intro st seen x h
    cases st with
    | nil => simp [ancWalk] at h; exact Or.inl h
    | cons a rest =>
      simp only [ancWalk] at h
      split_ifs at h with ha
      · rcases ih _ _ x h with h | ⟨s, hs, hx⟩
        · exact Or.inl h
        · exact Or.inr ⟨s, List.mem_cons_of_mem _ hs, hx⟩
      · rcases ih _ _ x h with h | ⟨s, hs, hx⟩
        · rcases List.mem_cons.mp h with rfl | h
          · exact Or.inr ⟨x, List.mem_cons_self .., Anc.refl x⟩
          · exact Or.inl h
        · rcases List.mem_append.mp hs with hs | hs
          · exact Or.inr ⟨a, List.mem_cons_self .., Anc.step a s x hs hx⟩
          · exact Or.inr ⟨s, List.mem_cons_of_mem _ hs, hx⟩

theorem findBase_sound (ours : List Nat) (f : Nat) : ∀ (q vis : List Nat) (r : Nat), findBase parents ours f q vis = some r →
    r ∈ ours ∧ ∃ s ∈ q, Anc parents s r := by
  induction f with
  | zero => intro q vis r h; simp [findBase] at h
  | succ f ih =>
    intro q vis r h
    cases q with
    | nil => simp [findBase] at h
    | cons a rest =>
      simp only [findBase] at h
      split_ifs at h with h1 h2
      · obtain ⟨hr, s, hs, hx⟩ := ih _ _ r h
        exact ⟨hr, s, List.mem_cons_of_mem _ hs, hx⟩
      · simp at h; subst h; exact ⟨h2, a, List.mem_cons_self .., Anc.refl _⟩
      · obtain ⟨hr, s, hs, hx⟩ := ih _ _ r h
        refine ⟨hr, ?_⟩
        rcases List.mem_append.mp hs with hs | hs
        · exact ⟨s, List.mem_cons_of_mem _ hs, hx⟩
        · exact ⟨a, List.mem_cons_self .., Anc.step a s r hs hx⟩

/-- `base_is_common_ancestor`: whatever is returned is an ancestor of both commits. -/
theorem base_is_common_ancestor (fuel o t r : Nat) (h : mergeBase parents fuel o t = some r) :
    Anc parents o r ∧ Anc parents t r := by
  unfold mergeBase at h
  obtain ⟨hr, s, hs, hx⟩ := findBase_sound parents _ _ _ _ _ h
  have hs' : s = t := by simpa using hs
  subst hs'
  refine ⟨?_, hx⟩
  rcases ancWalk_sound parents fuel [o] [] r hr with h | ⟨s, hs, hx⟩
  · simp at h
  · have : s = o := by simpa using hs
    subst this; exact hx

/-- `none_iff_disjoint_histories` (the soundness half): when the two commits share no ancestor, there is no base. -/
theorem disjoint_histories_give_none (fuel o t : Nat) (h : ¬ ∃ r, Anc parents o r ∧ Anc parents t r) :
    mergeBase parents fuel o t = none := by
  cases hm : mergeBase parents fuel o t with
  | none => rfl
  | some r => exact absurd ⟨r, base_is_common_ancestor parents fuel o t r hm⟩ h

theorem ancWalk_keeps_seen (f : Nat) : ∀ (st seen : List Nat) (x : Nat), x ∈ seen → x ∈ ancWalk parents f st seen := by
  induction f with
  | zero => intro st seen x h; simpa [ancWalk] using h
  | succ f ih =>
    intro st seen x h
    cases st with
    | nil => simpa [ancWalk] using h
    | cons a rest =>
      simp only [ancWalk]
      split_ifs
      · exact ih _ _ x h
      · exact ih _ _ x (List.mem_cons_of_mem _ h)

/-- `base_self`: merging a commit with itself yields that commit. -/
theorem base_self (fuel x : Nat) (hf : 0 < fuel) : mergeBase parents fuel x x = some x := by
  obtain ⟨f, rfl⟩ : ∃ f, fuel = f + 1 := ⟨fuel - 1, by omega⟩
  have hx : x ∈ ancWalk parents (f + 1) [x] [] := by
    simp only [ancWalk]
    simp
    exact ancWalk_keeps_seen parents f _ _ x (by simp)
  unfold mergeBase
  simp [findBase, hx]

end AetherVaultFormal.MergeBase
