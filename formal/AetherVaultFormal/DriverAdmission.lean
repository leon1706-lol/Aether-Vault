import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.admission`: who starts next, and when

A transfer starts when a worker is free and its bytes fit under the in-flight limit; a piece larger than the limit starts only
when nothing else runs, so the queue can never be stuck. Of the waiting transfers the one with the lowest class goes first,
the oldest among equals.
-/

namespace AetherVaultFormal.DriverAdmission

def mayStart (workers limit running inflight size : Nat) : Bool :=
  decide (running < workers ∧ (inflight + size ≤ limit ∨ running = 0))

theorem admit_bounds (w l r i s : Nat) (h : mayStart w l r i s = true) : r + 1 ≤ w ∧ (i + s ≤ l ∨ r = 0) := by
  simp only [mayStart, decide_eq_true_eq] at h
  omega

theorem no_deadlock (w l i s : Nat) (hw : 0 < w) : mayStart w l 0 i s = true := by
  simp [mayStart, hw]

/-- (index, class) of the first waiting transfer with the lowest class. -/
def pk : Nat → List Nat → Option (Nat × Nat)
  | _, [] => none
  | i, c :: cs =>
    match pk (i + 1) cs with
    | none => some (i, c)
    | some (j, d) => if c ≤ d then some (i, c) else some (j, d)

theorem pk_least (cs : List Nat) : ∀ i j d, pk i cs = some (j, d) → ∀ c ∈ cs, d ≤ c := by
  induction cs with
  | nil => intro i j d h; simp [pk] at h
  | cons c cs ih =>
    intro i j d h x hx
    simp only [pk] at h
    cases hr : pk (i + 1) cs with
    | none =>
      rw [hr] at h
      simp at h
      have hcs : cs = [] := by
        cases cs with
        | nil => rfl
        | cons y ys =>
          exfalso
          have := pk_some_of_cons y ys (i + 1)
          rw [hr] at this
          simp at this
      subst hcs
      simp at hx
      omega
    | some p =>
      obtain ⟨j', d'⟩ := p
      rw [hr] at h
      simp only at h
      rcases List.mem_cons.mp hx with hx | hx
      · split at h
        · simp at h; omega
        · rename_i hlt
          simp at h
          omega
      · have := ih (i + 1) j' d' hr x hx
        split at h
        · simp at h; omega
        · simp at h; omega
where
  pk_some_of_cons (y : Nat) (ys : List Nat) (i : Nat) : (pk i (y :: ys)).isSome = true := by
    simp only [pk]
    cases pk (i + 1) ys with
    | none => simp
    | some p =>
      obtain ⟨a, b⟩ := p
      simp only
      split <;> simp

example : pk 0 [2, 0, 1, 0] = some (1, 0) := by decide
example : mayStart 2 100 0 0 500 = true := by decide
example : mayStart 2 100 1 50 500 = false := by decide

end AetherVaultFormal.DriverAdmission
