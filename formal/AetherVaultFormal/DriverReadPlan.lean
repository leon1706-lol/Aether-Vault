import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.readplan`: which pieces a read touches

A file is a list of pieces (layers, chunks or the whole file). `plan sizes off len` lists, for a read of `len` bytes at
`off`, the touched pieces as `(index, offset in piece, count)`. Joined, the slices are exactly the requested part of
the file, a read past the end is cut, and no untouched piece appears.
-/

namespace AetherVaultFormal.DriverReadPlan

/-- Entries are `(piece index, offset inside the piece, bytes)`, indexes relative to the head of the list. -/
def plan : List Nat → Nat → Nat → List (Nat × Nat × Nat)
  | [], _, _ => []
  | s :: rest, off, len =>
    if len = 0 then []
    else if s ≤ off then (plan rest (off - s) len).map fun e => (e.1 + 1, e.2.1, e.2.2)
    else
      let n := min len (s - off)
      (0, off, n) :: (plan rest 0 (len - n)).map fun e => (e.1 + 1, e.2.1, e.2.2)

/-- The bytes a plan reads from concrete pieces. -/
def apply {α : Type} (ps : List (List α)) (es : List (Nat × Nat × Nat)) : List α :=
  es.flatMap fun e => ((ps.getD e.1 []).drop e.2.1).take e.2.2

theorem apply_nil {α : Type} (ps : List (List α)) : apply ps [] = [] := rfl

theorem apply_shift {α : Type} (p : List α) (ps : List (List α)) (es : List (Nat × Nat × Nat)) :
    apply (p :: ps) (es.map fun e => (e.1 + 1, e.2.1, e.2.2)) = apply ps es := by
  induction es with
  | nil => rfl
  | cons e es ih =>
    simp only [apply, List.map_cons, List.flatMap_cons, List.getD_cons_succ] at ih ⊢
    rw [ih]

theorem take_drop_head {α : Type} (p q : List α) (off len : Nat) (h : off < p.length) :
    ((p ++ q).drop off).take len
      = ((p.drop off).take (min len (p.length - off))) ++ q.take (len - min len (p.length - off)) := by
  rw [List.drop_append, List.take_append]
  have hn : off - p.length = 0 := by omega
  have hl : (p.drop off).length = p.length - off := by simp
  rw [hn, hl, List.drop_zero]
  by_cases hle : len ≤ p.length - off
  · have : min len (p.length - off) = len := by omega
    rw [this]
    have h0 : len - (p.length - off) = 0 := by omega
    have h1 : len - len = 0 := by omega
    rw [h0, h1]
  · have : min len (p.length - off) = p.length - off := by omega
    rw [this]
    have h2 : (p.drop off).take len = (p.drop off).take (p.length - off) := by
      rw [List.take_of_length_le (by simp; omega), List.take_of_length_le (by simp)]
    rw [h2]

/-- Joined slices of the planned pieces equal the requested slice of the file, for every offset and length. -/
theorem plan_correct {α : Type} (ps : List (List α)) (off len : Nat) :
    apply ps (plan (ps.map List.length) off len) = ((ps.flatten).drop off).take len := by
  induction ps generalizing off len with
  | nil => simp [plan, apply]
  | cons p ps ih =>
    by_cases hl : len = 0
    · simp [plan, hl, apply]
    · by_cases ho : p.length ≤ off
      · simp only [List.map_cons, plan, hl, ho, ite_true, ite_false, List.flatten_cons]
        rw [apply_shift, ih, List.drop_append, List.drop_eq_nil_of_le ho, List.nil_append]
      · have ho' : off < p.length := by omega
        simp only [List.map_cons, plan, hl, ite_false, List.flatten_cons]
        have hs : ¬ (p.length ≤ off) := ho
        simp only [hs, ite_false]
        simp only [apply, List.flatMap_cons, List.getD_cons_zero]
        have := apply_shift p ps (plan (ps.map List.length) 0 (len - min len (p.length - off)))
        simp only [apply] at this
        rw [this]
        have h2 := ih 0 (len - min len (p.length - off))
        simp only [apply] at h2
        rw [h2, take_drop_head p _ off len ho']
        simp

/-- Every planned entry lies inside its piece, has at least one byte, and names an existing piece. -/
theorem plan_inside (sizes : List Nat) (off len : Nat) :
    ∀ e ∈ plan sizes off len, e.1 < sizes.length ∧ 0 < e.2.2 ∧ e.2.1 + e.2.2 ≤ sizes.getD e.1 0 := by
  induction sizes generalizing off len with
  | nil => simp [plan]
  | cons s rest ih =>
    intro e he
    by_cases hl : len = 0
    · simp [plan, hl] at he
    · by_cases ho : s ≤ off
      · simp only [plan, hl, ho, ite_true, ite_false, List.mem_map] at he
        obtain ⟨e', he', rfl⟩ := he
        have := ih _ _ e' he'
        simp only [List.length_cons, List.getD_cons_succ]
        omega
      · simp only [plan, hl, ho, ite_false, List.mem_cons, List.mem_map] at he
        rcases he with rfl | ⟨e', he', rfl⟩
        · simp only [List.length_cons, List.getD_cons_zero]
          omega
        · have := ih _ _ e' he'
          simp only [List.length_cons, List.getD_cons_succ]
          omega

/-- The planned bytes add up to the request, cut at the end of the file. -/
theorem plan_total (sizes : List Nat) (off len : Nat) :
    ((plan sizes off len).map fun e => e.2.2).sum = min len (sizes.sum - off) := by
  induction sizes generalizing off len with
  | nil => simp [plan]
  | cons s rest ih =>
    by_cases hl : len = 0
    · simp [plan, hl]
    · by_cases ho : s ≤ off
      · simp only [plan, hl, ho, ite_true, ite_false, List.map_map, List.sum_cons]
        have := ih (off - s) len
        simp only [Function.comp_def] at this ⊢
        rw [this]
        omega
      · simp only [plan, hl, ho, ite_false, List.map_cons, List.sum_cons, List.map_map]
        have := ih 0 (len - min len (s - off))
        simp only [Function.comp_def] at this ⊢
        rw [this]
        omega

/-- A read at or past the end plans nothing. -/
theorem plan_past_end (sizes : List Nat) (off len : Nat) (h : sizes.sum ≤ off) : plan sizes off len = [] := by
  induction sizes generalizing off len with
  | nil => simp [plan]
  | cons s rest ih =>
    by_cases hl : len = 0
    · simp [plan, hl]
    · have ho : s ≤ off := by simp at h; omega
      simp only [plan, hl, ho, ite_true, ite_false]
      rw [ih (off - s) len (by simp at h; omega)]
      rfl

example : plan [3, 4, 5] 2 6 = [(0, 2, 1), (1, 0, 4), (2, 0, 1)] := by decide

end AetherVaultFormal.DriverReadPlan
