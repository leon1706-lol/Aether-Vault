import Mathlib.Data.List.Basic

/-!
# `av_sdk.storage.cover_problem`: the pieces of a file cover it exactly once

A file entry lists pieces as `(offset, size)` in order. The entry is accepted only if every piece starts where the
previous one ended and the sizes add up to the file size. Then every byte below the size is in exactly one piece and no
byte at or past the size is in any piece, so a read plan built from the pieces can never miss or double a byte.
-/

namespace AetherVaultFormal.DriverSnapshot

/-- Every piece starts where the previous one ended; `next` is the expected start of the first. -/
def contiguous : Nat → List (Nat × Nat) → Bool
  | _, [] => true
  | next, (o, s) :: rest => o == next && contiguous (next + s) rest

def total (ps : List (Nat × Nat)) : Nat := (ps.map Prod.snd).sum

inductive Problem
  | gap
  | sum
  deriving DecidableEq

/-- `cover_problem`: the first problem found, or none. A gap is reported before a wrong sum. -/
def problem (size : Nat) (ps : List (Nat × Nat)) : Option Problem :=
  if contiguous 0 ps then (if total ps == size then none else some .sum) else some .gap

def contains (b : Nat) (p : Nat × Nat) : Bool := p.1 ≤ b && b < p.1 + p.2

theorem contiguous_start (next : Nat) (ps : List (Nat × Nat)) (h : contiguous next ps = true) :
    ∀ q ∈ ps, next ≤ q.1 := by
  induction ps generalizing next with
  | nil => simp
  | cons p rest ih =>
    obtain ⟨o, s⟩ := p
    simp only [contiguous, Bool.and_eq_true, beq_iff_eq] at h
    intro q hq
    rcases List.mem_cons.mp hq with rfl | hq
    · omega
    · have := ih (next + s) h.2 q hq
      omega

/-- Every byte inside the file is in exactly one piece, every byte outside is in none. -/
theorem exactly_once (next : Nat) (ps : List (Nat × Nat)) (h : contiguous next ps = true) (b : Nat) :
    (ps.filter (contains b)).length = if next ≤ b ∧ b < next + total ps then 1 else 0 := by
  induction ps generalizing next with
  | nil => simp [total]
  | cons p rest ih =>
    obtain ⟨o, s⟩ := p
    simp only [contiguous, Bool.and_eq_true, beq_iff_eq] at h
    obtain ⟨ho, hr⟩ := h
    subst ho
    have ih' := ih (o + s) hr
    have hstart := contiguous_start (o + s) rest hr
    simp only [total, List.map_cons, List.sum_cons] at ih' ⊢
    by_cases hb : b < o + s
    · -- b is not past the first piece: no later piece can hold it
      have hrest : rest.filter (contains b) = [] := by
        apply List.filter_eq_nil_iff.mpr
        intro q hq
        have := hstart q hq
        simp only [contains, Bool.and_eq_true, decide_eq_true_eq]
        omega
      by_cases hob : o ≤ b
      · have : contains b (o, s) = true := by simp [contains]; omega
        simp [this, hrest, hob]
        omega
      · have : contains b (o, s) = false := by simp [contains]; omega
        simp [this, hrest]
        omega
    · have : contains b (o, s) = false := by simp [contains]; omega
      simp only [List.filter_cons, this]
      simp only [Bool.false_eq_true, ↓reduceIte]
      rw [ih']
      by_cases hr2 : o + s ≤ b ∧ b < o + s + (rest.map Prod.snd).sum
      · simp [hr2]
        omega
      · simp [hr2]
        omega

/-- Accepted entries cover the file exactly once. -/
theorem accepted_covers_once (size : Nat) (ps : List (Nat × Nat)) (h : problem size ps = none) (b : Nat) :
    (ps.filter (contains b)).length = if b < size then 1 else 0 := by
  unfold problem at h
  split_ifs at h with h1 h2
  have := exactly_once 0 ps h1 b
  have h3 : total ps = size := by simpa using h2
  rw [this, h3]
  by_cases hb : b < size <;> simp [hb]

/-- A gap or an overlap is always refused: a piece that does not start at the end of the previous one. -/
theorem displaced_piece_refused (size o s : Nat) (rest : List (Nat × Nat)) (h : o ≠ 0) :
    problem size ((o, s) :: rest) = some .gap := by
  simp [problem, contiguous, h]

/-- The accepted pieces account for exactly `size` bytes. -/
theorem accepted_total (size : Nat) (ps : List (Nat × Nat)) (h : problem size ps = none) : total ps = size := by
  unfold problem at h
  split_ifs at h with h1 h2
  simpa using h2

/-- No pieces describe only the empty file. -/
theorem empty_pieces (size : Nat) : problem size [] = if size = 0 then none else some .sum := by
  simp [problem, contiguous, total]
  split_ifs <;> simp_all

example : problem 10 [(0, 4), (4, 6)] = none := by decide
example : problem 10 [(0, 4), (5, 5)] = some .gap := by decide
example : problem 10 [(0, 4), (4, 5)] = some .sum := by decide

end AetherVaultFormal.DriverSnapshot
