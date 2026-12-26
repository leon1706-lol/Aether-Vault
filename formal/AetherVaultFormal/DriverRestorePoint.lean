/-!
# `av_driver.rules.restorepoint` and the overlay's restore points

Going back gives exactly the state at that point, the state before going back is kept as a point, and cleaning up never
changes another point. The newest point always survives a clean-up.
-/

namespace AetherVaultFormal.DriverRestorePoint

/-! ## Which points are kept -/

def bucket (age : Nat) : Nat := if age < 86400 then age / 3600 else 24 + age / 86400

structure Acc where
  out : List Nat := []
  buckets : List Nat := []
  total : Nat := 0
deriving Repr

/-- `p` is (index, age, size). -/
def step (maxPoints budget : Nat) (a : Acc) (p : Nat × Nat × Nat) : Acc :=
  if decide (6 ≤ p.1) && a.buckets.contains (bucket p.2.1) then a
  else if decide (maxPoints ≤ a.out.length) then a
  else if !a.out.isEmpty && decide (budget < a.total + p.2.2) then a
  else ⟨a.out ++ [p.1], a.buckets ++ [bucket p.2.1], a.total + p.2.2⟩

def number : Nat → List (Nat × Nat) → List (Nat × Nat × Nat)
  | _, [] => []
  | i, p :: r => (i, p.1, p.2) :: number (i + 1) r

def run (maxPoints budget : Nat) (points : List (Nat × Nat)) : Acc := (number 0 points).foldl (step maxPoints budget) {}

def kept (maxPoints budget : Nat) (points : List (Nat × Nat)) : List Nat := (run maxPoints budget points).out

structure Good (maxPoints budget : Nat) (a : Acc) : Prop where
  count : a.out.length ≤ maxPoints
  size : a.total ≤ budget ∨ a.out.length ≤ 1

theorem step_good (maxPoints budget : Nat) (a : Acc) (p : Nat × Nat × Nat) (g : Good maxPoints budget a) :
    Good maxPoints budget (step maxPoints budget a p) := by
  unfold step
  split
  · exact g
  split
  · exact g
  rename_i hc
  split
  · exact g
  rename_i hs
  simp only [decide_eq_true_eq, Nat.not_le] at hc
  refine ⟨by simp; omega, ?_⟩
  cases hout : a.out with
  | nil => exact Or.inr (by simp)
  | cons x r =>
    simp [hout] at hs
    exact Or.inl hs

theorem fold_good (maxPoints budget : Nat) : ∀ (l : List (Nat × Nat × Nat)) (a : Acc),
    Good maxPoints budget a → Good maxPoints budget (l.foldl (step maxPoints budget) a)
  | [], _, g => g
  | p :: r, a, g => fold_good maxPoints budget r _ (step_good maxPoints budget a p g)

theorem never_more_than_the_limit (maxPoints budget : Nat) (points : List (Nat × Nat)) :
    (kept maxPoints budget points).length ≤ maxPoints :=
  (fold_good _ _ _ _ ⟨by simp, by simp⟩).count

/-- Over the size budget only when a single point is left. -/
theorem within_the_budget_or_alone (maxPoints budget : Nat) (points : List (Nat × Nat)) :
    (run maxPoints budget points).total ≤ budget ∨ (kept maxPoints budget points).length ≤ 1 :=
  (fold_good maxPoints budget _ _ ⟨by simp, by simp⟩).size

theorem step_keeps (maxPoints budget : Nat) (a : Acc) (p : Nat × Nat × Nat) (x : Nat) (h : x ∈ a.out) :
    x ∈ (step maxPoints budget a p).out := by
  unfold step
  repeat' split
  all_goals first | exact h | exact List.mem_append_left _ h

theorem fold_keeps (maxPoints budget x : Nat) : ∀ (l : List (Nat × Nat × Nat)) (a : Acc),
    x ∈ a.out → x ∈ (l.foldl (step maxPoints budget) a).out
  | [], _, h => h
  | p :: r, a, h => fold_keeps maxPoints budget x r _ (step_keeps maxPoints budget a p x h)

theorem newest_survives (maxPoints budget : Nat) (p : Nat × Nat) (r : List (Nat × Nat)) (h : 0 < maxPoints) :
    0 ∈ kept maxPoints budget (p :: r) := by
  unfold kept run
  simp only [number, List.foldl_cons]
  apply fold_keeps
  simp [step, Nat.ne_of_gt h]

/-! ## Saving, going back, cleaning up -/

abbrev Work := List (Nat × Nat)

structure Store where
  current : Work
  points : List (Nat × Work)
  next : Nat

def lookup (id : Nat) (points : List (Nat × Work)) : Option Work := (points.find? (fun p => p.1 == id)).map (·.2)

def save (s : Store) : Store := ⟨s.current, (s.next, s.current) :: s.points, s.next + 1⟩

def restore (s : Store) (id : Nat) : Store :=
  match lookup id s.points with
  | none => s
  | some w => ⟨w, (save s).points, (save s).next⟩

def prune (s : Store) (keep : Nat → Bool) : Store := ⟨s.current, s.points.filter (fun p => keep p.1), s.next⟩

theorem restore_of_a_known_point (s : Store) (id : Nat) (w : Work) (h : lookup id s.points = some w) :
    restore s id = ⟨w, (s.next, s.current) :: s.points, s.next + 1⟩ := by
  unfold restore
  rw [h]
  rfl

theorem restore_gives_that_state (s : Store) (id : Nat) (w : Work) (h : lookup id s.points = some w) :
    (restore s id).current = w := by
  rw [restore_of_a_known_point s id w h]

theorem state_before_going_back_is_kept (s : Store) (id : Nat) (w : Work) (h : lookup id s.points = some w) :
    lookup s.next (restore s id).points = some s.current := by
  rw [restore_of_a_known_point s id w h]
  simp [lookup]

theorem going_back_changes_no_point (s : Store) (id : Nat) (p : Nat × Work) (h : p ∈ s.points) :
    p ∈ (restore s id).points := by
  unfold restore
  split
  · exact h
  · exact List.mem_cons_of_mem _ h

theorem cleaning_up_changes_no_point (s : Store) (keep : Nat → Bool) (p : Nat × Work) (h : p ∈ (prune s keep).points) :
    p ∈ s.points :=
  (List.mem_filter.mp h).1

theorem cleaning_up_keeps_what_is_wanted (s : Store) (keep : Nat → Bool) (p : Nat × Work) (h : p ∈ s.points)
    (k : keep p.1 = true) : p ∈ (prune s keep).points :=
  List.mem_filter.mpr ⟨h, k⟩

example : kept 24 100 [(0, 60), (10, 60), (20, 30)] = [0, 2] := by decide

end AetherVaultFormal.DriverRestorePoint
