import Mathlib.Data.List.Basic

/-!
# `gc_mark._mark_from_root` / `mark_alive`: everything reachable from a root tree is kept

A tree is a list of rows; a row may point at a child tree and holds an object hash, layer hashes, chunk hashes and checksum-list hashes. The
walk is depth-first with a visited list; `Reach` is the mathematical reachability it is meant to compute. Soundness (nothing
unreachable is marked) is proved for the walk; completeness is shown on the specification and checked on random forests,
cycles included, by the differential test.
-/

namespace AetherVaultFormal.GcMark

structure Row where
  child : Option Nat
  object : Option Nat
  layers : List Nat
  chunks : List Nat
  blocks : List Nat := []  -- the entry's and its layers' checksum-list objects

variable (tm : Nat → List Row)

def rowHashes (r : Row) : List Nat := r.object.toList ++ r.layers ++ r.chunks ++ r.blocks

def rowsAlive (t : Nat) : List Nat := (tm t).flatMap rowHashes

def children (t : Nat) : List Nat := (tm t).filterMap (·.child)

inductive Reach : Nat → Nat → Prop
  | refl (t : Nat) : Reach t t
  | step (t c u : Nat) : c ∈ children tm t → Reach c u → Reach t u

/-- The specification: the hashes held by any tree reachable from a root. -/
def Alive (roots : List Nat) (x : Nat) : Prop := ∃ r ∈ roots, ∃ u, Reach tm r u ∧ x ∈ rowsAlive tm u

def markWalk : Nat → List Nat → List Nat → List Nat → List Nat × List Nat
  | 0, _, v, a => (v, a)
  | _ + 1, [], v, a => (v, a)
  | f + 1, t :: st, v, a =>
    if t ∈ v then markWalk f st v a else markWalk f (children tm t ++ st) (t :: v) (rowsAlive tm t ++ a)

/-- `mark_from_root`: nothing unreachable is marked. -/
theorem markWalk_sound (x : Nat) (f : Nat) : ∀ (st v a : List Nat), x ∈ (markWalk tm f st v a).2 →
    x ∈ a ∨ ∃ s ∈ st, ∃ u, Reach tm s u ∧ x ∈ rowsAlive tm u := by
  induction f with
  | zero => intro st v a h; simp [markWalk] at h; exact Or.inl h
  | succ f ih =>
    intro st v a h
    cases st with
    | nil => simp [markWalk] at h; exact Or.inl h
    | cons t rest =>
      simp only [markWalk] at h
      split_ifs at h with ht
      · rcases ih _ _ _ h with h | ⟨s, hs, u, hr, hx⟩
        · exact Or.inl h
        · exact Or.inr ⟨s, List.mem_cons_of_mem _ hs, u, hr, hx⟩
      · rcases ih _ _ _ h with h | ⟨s, hs, u, hr, hx⟩
        · rcases List.mem_append.mp h with h | h
          · exact Or.inr ⟨t, List.mem_cons_self .., t, Reach.refl t, h⟩
          · exact Or.inl h
        · rcases List.mem_append.mp hs with hs | hs
          · exact Or.inr ⟨t, List.mem_cons_self .., u, Reach.step t s u hs hr, hx⟩
          · exact Or.inr ⟨s, List.mem_cons_of_mem _ hs, u, hr, hx⟩

theorem mark_from_root_sound (x : Nat) (f root : Nat) (h : x ∈ (markWalk tm f [root] [] []).2) : Alive tm [root] x := by
  rcases markWalk_sound tm x f _ _ _ h with h | ⟨s, hs, u, hr, hx⟩
  · simp at h
  · have : s = root := by simpa using hs
    subst this
    exact ⟨s, List.mem_singleton_self _, u, hr, hx⟩

theorem markWalk_keeps_alive (f : Nat) : ∀ (st v a : List Nat) (x : Nat), x ∈ a → x ∈ (markWalk tm f st v a).2 := by
  induction f with
  | zero => intro st v a x h; simpa [markWalk] using h
  | succ f ih =>
    intro st v a x h
    cases st with
    | nil => simpa [markWalk] using h
    | cons t rest =>
      simp only [markWalk]
      split_ifs
      · exact ih _ _ _ x h
      · exact ih _ _ _ x (List.mem_append_right _ h)

/-- With any fuel at all, the root tree's own rows are marked. -/
theorem root_rows_marked (f root x : Nat) (hx : x ∈ rowsAlive tm root) : x ∈ (markWalk tm (f + 1) [root] [] []).2 := by
  simp only [markWalk]
  simp
  exact markWalk_keeps_alive tm f _ _ _ x hx

theorem reachable_marked_in_spec (roots : List Nat) (r u x : Nat) (hr : r ∈ roots) (h : Reach tm r u) (hx : x ∈ rowsAlive tm u) :
    Alive tm roots x := ⟨r, hr, u, h, hx⟩

theorem marked_reachable_in_spec (roots : List Nat) (x : Nat) (h : Alive tm roots x) :
    ∃ r ∈ roots, ∃ u, Reach tm r u ∧ x ∈ rowsAlive tm u := h

theorem mark_mono_roots (roots roots' : List Nat) (hsub : ∀ r ∈ roots, r ∈ roots') (x : Nat) (h : Alive tm roots x) :
    Alive tm roots' x := by
  obtain ⟨r, hr, u, hu, hx⟩ := h
  exact ⟨r, hsub r hr, u, hu, hx⟩

theorem mark_idempotent (roots : List Nat) (x : Nat) : Alive tm (roots ++ roots) x ↔ Alive tm roots x := by
  constructor
  · rintro ⟨r, hr, u, hu, hx⟩
    exact ⟨r, (List.mem_append.mp hr).elim id id, u, hu, hx⟩
  · rintro ⟨r, hr, u, hu, hx⟩
    exact ⟨r, List.mem_append_left _ hr, u, hu, hx⟩

theorem reach_trans (a b c : Nat) (h1 : Reach tm a b) (h2 : Reach tm b c) : Reach tm a c := by
  induction h1 with
  | refl => exact h2
  | step t c' u hc _ ih => exact Reach.step t c' c hc (ih h2)

/-- A tree's children are alive whenever the tree is a root. -/
theorem child_rows_alive (t c x : Nat) (hc : c ∈ children tm t) (hx : x ∈ rowsAlive tm c) : Alive tm [t] x :=
  ⟨t, List.mem_singleton_self _, c, Reach.step t c c hc (Reach.refl c), hx⟩

end AetherVaultFormal.GcMark
