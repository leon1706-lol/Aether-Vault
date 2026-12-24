/-!
# `av_driver.rules.gpubatch`: several small tensors in one transfer

Within a batch the tensors never overlap, a shared batch never exceeds the buffer, and every tensor with bytes is carried
exactly once, in input order.
-/

namespace AetherVaultFormal.DriverGpuBatch

structure Slot where
  index : Nat
  offset : Nat
  size : Nat
deriving Repr, DecidableEq

structure State where
  done : List (List Slot) := []
  current : List Slot := []
  used : Nat := 0

def alignUp (n a : Nat) : Nat := (n + a - 1) / a * a

def flush (s : State) : State := if s.current.isEmpty then s else ⟨s.done ++ [s.current], [], 0⟩

def step (capacity align : Nat) (s : State) (p : Nat × Nat) : State :=
  let (index, size) := p
  if size = 0 then s
  else
    let offset := alignUp s.used align
    if !s.current.isEmpty && decide (capacity < offset + size) then
      ⟨s.done ++ [s.current], [⟨index, 0, size⟩], size⟩
    else
      ⟨s.done, s.current ++ [⟨index, offset, size⟩], offset + size⟩

def number : Nat → List Nat → List (Nat × Nat)
  | _, [] => []
  | i, x :: r => (i, x) :: number (i + 1) r

def pack (capacity align : Nat) (sizes : List Nat) : List (List Slot) :=
  (flush ((number 0 sizes).foldl (step capacity align) {})).done

/-- Slots follow one another: each starts at or after the end of the one before. -/
def Apart : List Slot → Prop
  | [] => True
  | [_] => True
  | a :: b :: r => a.offset + a.size ≤ b.offset ∧ Apart (b :: r)

def items (s : State) : List Slot := s.done.flatten ++ s.current

theorem align_ge (n a : Nat) (h : 0 < a) : n ≤ alignUp n a := by
  unfold alignUp
  have h1 := Nat.div_add_mod (n + a - 1) a
  have h2 := Nat.mod_lt (n + a - 1) h
  rw [Nat.mul_comm] at h1
  omega

theorem apart_append (a : Slot) : ∀ (l : List Slot), Apart l → (∀ x ∈ l, x.offset + x.size ≤ a.offset) → Apart (l ++ [a])
  | [], _, _ => trivial
  | [b], _, h => ⟨h b (by simp), trivial⟩
  | b :: c :: r, hl, h =>
    ⟨hl.1, apart_append a (c :: r) hl.2 (fun x hx => h x (List.mem_cons_of_mem _ hx))⟩

/-- What every state satisfies when the alignment is positive. -/
structure Good (capacity : Nat) (s : State) : Prop where
  apart : Apart s.current
  within : ∀ x ∈ s.current, x.offset + x.size ≤ s.used
  fits : s.current = [] ∨ s.current.length = 1 ∨ s.used ≤ capacity
  empty : s.current = [] → s.used = 0
  batches : ∀ b ∈ s.done, Apart b ∧ (b.length = 1 ∨ ∀ x ∈ b, x.offset + x.size ≤ capacity)

theorem close_batch (capacity : Nat) (s : State) (g : Good capacity s) (h : s.current ≠ []) :
    Apart s.current ∧ (s.current.length = 1 ∨ ∀ x ∈ s.current, x.offset + x.size ≤ capacity) := by
  rcases g.fits with e | o | f
  · exact absurd e h
  · exact ⟨g.apart, Or.inl o⟩
  refine ⟨g.apart, Or.inr (fun x hx => ?_)⟩
  · exact Nat.le_trans (g.within x hx) f

theorem flush_batches (capacity : Nat) (s : State) (g : Good capacity s) :
    ∀ b ∈ (flush s).done, Apart b ∧ (b.length = 1 ∨ ∀ x ∈ b, x.offset + x.size ≤ capacity) := by
  intro b hb
  unfold flush at hb
  split at hb
  · exact g.batches b hb
  · rename_i h
    rcases List.mem_append.mp hb with hb | hb
    · exact g.batches b hb
    · simp at hb
      subst hb
      exact close_batch capacity s g (by simpa [List.isEmpty_iff] using h)

theorem step_good (capacity align : Nat) (ha : 0 < align) (s : State) (p : Nat × Nat) (g : Good capacity s) :
    Good capacity (step capacity align s p) := by
  obtain ⟨index, size⟩ := p
  unfold step
  dsimp only
  split
  · exact g
  rename_i _
  split
  · rename_i hfull
    simp only [Bool.and_eq_true, Bool.not_eq_true', List.isEmpty_eq_false_iff, decide_eq_true_eq] at hfull
    refine ⟨trivial, by simp, Or.inr (Or.inl rfl), by simp, ?_⟩
    intro b hb
    rcases List.mem_append.mp hb with hb | hb
    · exact g.batches b hb
    · simp at hb
      subst hb
      exact close_batch capacity s g hfull.1
  · rename_i hfit
    have hge := align_ge s.used align ha
    refine ⟨apart_append _ _ g.apart (fun x hx => Nat.le_trans (g.within x hx) hge), ?_, ?_, by simp, g.batches⟩
    · intro x hx
      rcases List.mem_append.mp hx with hx | hx
      · have := g.within x hx
        dsimp only
        omega
      · simp at hx
        subst hx
        exact Nat.le_refl _
    · right
      by_cases hc : s.current = []
      · left
        simp [hc]
      · right
        simp only [Bool.and_eq_true, Bool.not_eq_true', List.isEmpty_eq_false_iff, decide_eq_true_eq, not_and, Nat.not_lt] at hfit
        exact hfit hc

theorem start_good (capacity : Nat) : Good capacity {} := ⟨trivial, by simp, Or.inl rfl, fun _ => rfl, by simp⟩

theorem fold_good (capacity align : Nat) (ha : 0 < align) : ∀ (l : List (Nat × Nat)) (s : State),
    Good capacity s → Good capacity (l.foldl (step capacity align) s)
  | [], _, g => g
  | p :: r, s, g => fold_good capacity align ha r _ (step_good capacity align ha s p g)

/-- No two tensors of a batch overlap, and a batch that is shared stays inside the buffer. -/
theorem batches_never_overlap_and_fit (capacity align : Nat) (ha : 0 < align) (sizes : List Nat) :
    ∀ b ∈ pack capacity align sizes, Apart b ∧ (b.length = 1 ∨ ∀ x ∈ b, x.offset + x.size ≤ capacity) :=
  flush_batches capacity _ (fold_good capacity align ha _ _ (start_good capacity))

def carried (s : State) : List (Nat × Nat) := (items s).map (fun x => (x.index, x.size))

theorem flush_carried (s : State) : carried (flush s) = carried s := by
  unfold flush carried items
  split <;> simp

theorem step_carried (capacity align : Nat) (s : State) (p : Nat × Nat) :
    carried (step capacity align s p) = carried s ++ (if p.2 = 0 then [] else [p]) := by
  obtain ⟨index, size⟩ := p
  unfold step
  dsimp only
  split
  · simp
  split
  · simp [carried, items]
  · simp [carried, items]

/-- Every tensor with bytes is carried exactly once, in input order; empty ones need no transfer. -/
theorem every_tensor_once_in_order (capacity align : Nat) (sizes : List Nat) :
    (pack capacity align sizes).flatten.map (fun x => (x.index, x.size)) =
      (number 0 sizes).filter (fun p => p.2 != 0) := by
  have key : ∀ (l : List (Nat × Nat)) (s : State),
      carried (l.foldl (step capacity align) s) = carried s ++ l.filter (fun p => p.2 != 0) := by
    intro l
    induction l with
    | nil => simp
    | cons p r ih =>
      intro s
      rw [List.foldl_cons, ih, step_carried, List.filter_cons]
      by_cases h : p.2 = 0 <;> simp [h]
  have flat : ∀ s : State, (flush s).done.flatten.map (fun x => (x.index, x.size)) = carried s := by
    intro s
    unfold flush carried items
    split
    · rename_i h
      simp [List.isEmpty_iff.mp h]
    · simp
  unfold pack
  rw [flat, key]
  simp [carried, items]

example : (pack 100 16 [10, 0, 80, 200, 3]).map (fun b => b.map (·.index)) = [[0, 2], [3], [4]] := by decide

end AetherVaultFormal.DriverGpuBatch
