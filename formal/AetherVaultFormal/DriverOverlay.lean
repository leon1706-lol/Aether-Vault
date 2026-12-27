/-!
# `av_driver.rules.overlay`: a writable view over a pinned base

A tree is a list with one slot per path: `none` means the path is absent, `some c` that it holds content `c`. The overlay never
touches the base: a view is the base with a list of operations applied (write, delete, rename). `diff` lists the slots that
differ, `apply` puts such a diff on a base. What is committed is `apply base (diff base view)`, and it equals the view. A branch
that moved since the mount is refused unless the target branch is new.
-/

namespace AetherVaultFormal.DriverOverlay

abbrev Tree := List (Option Nat)
abbrev Change := Option (Option Nat)

/-- Operations: `(0, i, v)` write, `(1, i, _)` delete, `(2, i, j)` rename `i` to `j`. A rename of an absent source does nothing. -/
def step (t : Tree) (op : Nat × Nat × Nat) : Tree :=
  if op.1 = 0 then t.set op.2.1 (some op.2.2)
  else if op.1 = 1 then t.set op.2.1 none
  else
    match t[op.2.1]? with
    | some (some c) => if op.2.1 = op.2.2 then t else (t.set op.2.2 (some c)).set op.2.1 none
    | _ => t

def run (t : Tree) (ops : List (Nat × Nat × Nat)) : Tree := ops.foldl step t

def diff (base view : Tree) : List Change := List.zipWith (fun x y => if x = y then none else some y) base view

def apply (base : Tree) (cs : List Change) : Tree := List.zipWith (fun b c => match c with | none => b | some v => v) base cs

/-- The branch gate: a commit goes ahead from the mounted tip, or onto a new branch. -/
def gate (base tip : Nat) (isNew : Bool) : Bool := isNew || base == tip

theorem length_step (t : Tree) (op : Nat × Nat × Nat) : (step t op).length = t.length := by
  unfold step
  split <;> try simp
  split <;> try simp
  split <;> try simp
  split <;> simp

theorem length_run (t : Tree) (ops : List (Nat × Nat × Nat)) : (run t ops).length = t.length := by
  induction ops generalizing t with
  | nil => rfl
  | cons o rest ih => simp only [run, List.foldl_cons] at *; rw [ih, length_step]

theorem write_reads_back (t : Tree) (i v : Nat) (h : i < t.length) : (step t (0, i, v))[i]? = some (some v) := by
  simp [step, List.getElem?_set_self h]

theorem delete_reads_back (t : Tree) (i x : Nat) (h : i < t.length) : (step t (1, i, x))[i]? = some none := by
  simp [step, List.getElem?_set_self h]

theorem rename_moves (t : Tree) (i j c : Nat) (hij : i ≠ j) (hi : i < t.length) (hj : j < t.length) (hc : t[i]? = some (some c)) :
    (step t (2, i, j))[j]? = some (some c) ∧ (step t (2, i, j))[i]? = some none := by
  have e : step t (2, i, j) = (t.set j (some c)).set i none := by simp [step, hc, hij]
  rw [e]
  constructor
  · rw [List.getElem?_set_ne hij, List.getElem?_set_self hj]
  · rw [List.getElem?_set_self (by simpa using hi)]

/-- Nothing is invented: another slot is never touched by a write. -/
theorem write_touches_one (t : Tree) (i j v : Nat) (h : i ≠ j) : (step t (0, i, v))[j]? = t[j]? := by
  simp [step, List.getElem?_set_ne h]

theorem apply_diff (base view : Tree) (h : base.length = view.length) : apply base (diff base view) = view := by
  induction base generalizing view with
  | nil => cases view with
    | nil => rfl
    | cons _ _ => simp at h
  | cons b bs ih => cases view with
    | nil => simp at h
    | cons v vs =>
      simp only [apply, diff, List.zipWith_cons_cons] at *
      by_cases hv : b = v
      · subst hv; simp; exact ih vs (by simpa using h)
      · simp [hv]; exact ih vs (by simpa using h)

theorem diff_self (t : Tree) : ∀ c ∈ diff t t, c = none := by
  induction t with
  | nil => simp [diff]
  | cons x xs ih => intro c hc; simp only [diff, List.zipWith_cons_cons, ite_true, List.mem_cons] at hc ih ⊢; rcases hc with h | h; exact h; exact ih c h

/-- Discarding the changes (a view equal to the base) leaves the base. -/
theorem discard_is_base (t : Tree) : apply t (diff t t) = t := apply_diff t t rfl

/-- What is committed equals the view built from the operations. -/
theorem commit_is_view (base : Tree) (ops : List (Nat × Nat × Nat)) : apply base (diff base (run base ops)) = run base ops :=
  apply_diff base _ (length_run base ops).symm

theorem gate_ok_iff (base tip : Nat) (isNew : Bool) : gate base tip isNew = true ↔ (isNew = true ∨ base = tip) := by
  simp [gate]

theorem moved_branch_refused (base tip : Nat) (h : base ≠ tip) : gate base tip false = false := by simp [gate, h]

example : run [some 1, none, some 3] [(0, 1, 9), (2, 0, 2), (1, 1, 0)] = [none, none, some 1] := by decide
example : gate 4 4 false = true := by decide

end AetherVaultFormal.DriverOverlay
