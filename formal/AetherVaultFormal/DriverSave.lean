/-!
# `av_driver.rules.save`: saving from the graphics card

What is committed is the value the program held at one single moment (when the copy was taken), writes afterwards do not
reach it, and "saved" is only said once that commit exists.
-/

namespace AetherVaultFormal.DriverSave

inductive Phase | idle | copying | writing | saved | failed
deriving DecidableEq, Repr

structure State where
  phase : Phase := .idle
  live : Nat := 1
  captured : Nat := 0
  stored : Nat := 0
deriving DecidableEq, Repr

inductive Event | write | save | copied | committed | error
deriving DecidableEq, Repr

def step (s : State) (e : Event) : State :=
  match e, s.phase with
  | .write, .copying => s
  | .write, _ => { s with live := s.live + 1 }
  | .save, .idle => { s with phase := .copying }
  | .save, .saved => { s with phase := .copying }
  | .save, .failed => { s with phase := .copying }
  | .copied, .copying => { s with phase := .writing, captured := s.live }
  | .committed, .writing => { s with phase := .saved, stored := s.captured }
  | .error, .copying => { s with phase := .failed }
  | .error, .writing => { s with phase := .failed }
  | _, _ => s

def Inv (s : State) : Prop := s.phase = .saved → s.stored = s.captured

theorem step_inv (s : State) (e : Event) (h : Inv s) : Inv (step s e) := by
  obtain ⟨p, l, c, t⟩ := s
  cases e <;> cases p <;> simp_all [step, Inv]

theorem saved_means_the_captured_values_are_committed (events : List Event) :
    (events.foldl step {}).phase = .saved → (events.foldl step {}).stored = (events.foldl step {}).captured := by
  have key : ∀ (l : List Event) (s : State), Inv s → Inv (l.foldl step s) := by
    intro l
    induction l with
    | nil => intro s h; exact h
    | cons e r ih => intro s h; exact ih _ (step_inv s e h)
  exact key events {} (by simp [Inv])

/-- Once the copy is taken, nothing the program writes changes what will be committed. -/
theorem later_writes_do_not_reach_the_copy (s : State) (h : s.phase = .writing) :
    (step s .write).captured = s.captured ∧ (step (step s .write) .committed).stored = s.captured := by
  obtain ⟨p, l, c, t⟩ := s
  simp at h
  subst h
  simp [step]

/-- The copy is the value of one moment: the program's writes are held back while it is taken. -/
theorem the_copy_is_one_moment (s : State) (h : s.phase = .copying) :
    step s .write = s ∧ (step s .copied).captured = s.live := by
  obtain ⟨p, l, c, t⟩ := s
  simp at h
  subst h
  simp [step]

theorem only_a_commit_stores (s : State) (e : Event) (h : e ≠ .committed) : (step s e).stored = s.stored := by
  obtain ⟨p, l, c, t⟩ := s
  cases e <;> cases p <;> simp_all [step]

-- a save really reaches "saved"
example : (([.save, .copied, .committed] : List Event).foldl step {}).phase = .saved := by decide

end AetherVaultFormal.DriverSave
