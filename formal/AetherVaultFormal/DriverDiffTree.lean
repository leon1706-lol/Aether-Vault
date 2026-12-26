/-!
# `av_driver.rules.difftree`: what a difference mount shows

A version is a map from path to content. The tree holds exactly the paths that differ, `old/` with the first version's
content and `new/` with the second's.
-/

namespace AetherVaultFormal.DriverDiffTree

abbrev Version := Nat → Option Nat

def inOld (a b : Version) (p : Nat) : Option Nat := if a p = b p then none else a p

def inNew (a b : Version) (p : Nat) : Option Nat := if a p = b p then none else b p

theorem old_side_is_first_version (a b : Version) (p h : Nat) (hs : inOld a b p = some h) : a p = some h := by
  unfold inOld at hs; split at hs
  · cases hs
  · exact hs

theorem new_side_is_second_version (a b : Version) (p h : Nat) (hs : inNew a b p = some h) : b p = some h := by
  unfold inNew at hs; split at hs
  · cases hs
  · exact hs

theorem unchanged_is_not_shown (a b : Version) (p : Nat) (h : a p = b p) : inOld a b p = none ∧ inNew a b p = none := by
  simp [inOld, inNew, h]

theorem every_difference_is_shown (a b : Version) (p : Nat) (h : a p ≠ b p) :
    (inOld a b p).isSome = true ∨ (inNew a b p).isSome = true := by
  simp only [inOld, inNew, if_neg h]
  cases ha : a p <;> cases hb : b p <;> simp_all

/-! The lists the code builds, over a version written as pairs with distinct paths. -/

def look (v : List (Nat × Nat)) (p : Nat) : Option Nat := (v.find? (·.1 = p)).map (·.2)

def added (a b : List (Nat × Nat)) : List Nat := (b.map (·.1)).filter (fun p => (look a p).isNone)
def removed (a b : List (Nat × Nat)) : List Nat := (a.map (·.1)).filter (fun p => (look b p).isNone)
def changed (a b : List (Nat × Nat)) : List Nat :=
  (a.map (·.1)).filter (fun p => (look b p).isSome && look a p != look b p)

def takeFirst (p : Nat → Bool) : List Nat → Option (Nat × List Nat)
  | [] => none
  | x :: xs => if p x then some (x, xs) else (takeFirst p xs).map (fun r => (r.1, x :: r.2))

def renames (a b : List (Nat × Nat)) : List Nat → List Nat → List (Nat × Nat)
  | [], _ => []
  | old :: rest, free =>
    match takeFirst (fun new => look b new == look a old) free with
    | some (new, left) => (old, new) :: renames a b rest left
    | none => renames a b rest free

theorem takeFirst_satisfies (p : Nat → Bool) (l : List Nat) (x : Nat) (left : List Nat)
    (h : takeFirst p l = some (x, left)) : p x = true := by
  induction l generalizing left with
  | nil => simp [takeFirst] at h
  | cons y ys ih =>
    simp only [takeFirst] at h
    split at h
    · rename_i hy
      simp at h
      exact h.1 ▸ hy
    · cases hr : takeFirst p ys with
      | none => simp [hr] at h
      | some r =>
        simp [hr] at h
        obtain ⟨h1, _⟩ := h
        exact ih r.2 (by rw [hr, ← h1])

theorem renamed_files_have_the_same_content (a b : List (Nat × Nat)) (gone free : List Nat) (pair : Nat × Nat)
    (h : pair ∈ renames a b gone free) : look b pair.2 = look a pair.1 := by
  induction gone generalizing free with
  | nil => simp [renames] at h
  | cons old rest ih =>
    simp only [renames] at h
    split at h
    · rename_i new left ht
      rcases List.mem_cons.mp h with rfl | hm
      · have := takeFirst_satisfies _ _ _ _ ht
        simpa using this
      · exact ih left hm
    · exact ih free h

theorem added_is_new (a b : List (Nat × Nat)) (p : Nat) (h : p ∈ added a b) : look a p = none := by
  simp [added, List.mem_filter] at h
  simp [look]
  obtain ⟨_, h2⟩ := h
  simpa [look] using h2

theorem changed_differs (a b : List (Nat × Nat)) (p : Nat) (h : p ∈ changed a b) : look a p ≠ look b p := by
  simp [changed, List.mem_filter] at h
  exact h.2.2

example : changed [(1, 10), (2, 20)] [(1, 11), (3, 20)] = [1] ∧ renames [(2, 20)] [(3, 20)] [2] [3] = [(2, 3)] := by
  decide

end AetherVaultFormal.DriverDiffTree
