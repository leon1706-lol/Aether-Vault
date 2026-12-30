import AetherVaultFormal.DriverAdmission

/-!
# Whole system: no deadlock, and waiting work ends

`waiting` holds the sizes of queued transfers, `running` those in flight. Fairness is stated as an assumption inside the
theorem: a scheduler that takes some enabled step whenever one exists.
-/

namespace AetherVaultFormal.DriverProgress

structure State where
  waiting : List Nat
  running : List Nat

inductive Step : Nat → Nat → State → State → Prop
  | start (w l size : Nat) (ahead behind running : List Nat)
      (ok : DriverAdmission.mayStart w l running.length running.sum size = true) :
      Step w l ⟨ahead ++ size :: behind, running⟩ ⟨ahead ++ behind, size :: running⟩
  | finish (w l size : Nat) (waiting before after : List Nat) :
      Step w l ⟨waiting, before ++ size :: after⟩ ⟨waiting, before ++ after⟩

/-- One step as a function: start `waiting[i]` or finish `running[i]`; `none` when that is no step. -/
def advance (w l : Nat) (s : State) (start : Bool) (i : Nat) : Option State :=
  if start then
    match s.waiting[i]? with
    | some size =>
      if DriverAdmission.mayStart w l s.running.length s.running.sum size = true then
        some ⟨s.waiting.eraseIdx i, size :: s.running⟩
      else none
    | none => none
  else if i < s.running.length then some ⟨s.waiting, s.running.eraseIdx i⟩ else none

theorem split_at (xs : List Nat) (i : Nat) (hi : i < xs.length) : xs = xs.take i ++ xs[i] :: xs.drop (i + 1) := by
  rw [← List.drop_eq_getElem_cons hi, List.take_append_drop]

/-- The function takes only steps of the relation. -/
theorem advance_is_step (w l : Nat) (s t : State) (start : Bool) (i : Nat) (h : advance w l s start i = some t) :
    Step w l s t := by
  obtain ⟨waiting, running⟩ := s
  cases start with
  | true =>
    simp only [advance, if_true] at h
    split at h
    · rename_i size found
      split at h
      · rename_i ok
        obtain ⟨hi, rfl⟩ := List.getElem?_eq_some_iff.mp found
        cases h
        have step := Step.start w l waiting[i] (waiting.take i) (waiting.drop (i + 1)) running ok
        rw [← split_at waiting i hi, ← List.eraseIdx_eq_take_drop_succ] at step
        exact step
      · exact absurd h (by simp)
    · exact absurd h (by simp)
  | false =>
    simp only [advance, Bool.false_eq_true, if_false] at h
    split at h
    · rename_i hi
      cases h
      have step := Step.finish w l running[i] waiting (running.take i) (running.drop (i + 1))
      rw [← split_at running i hi, ← List.eraseIdx_eq_take_drop_succ] at step
      exact step
    · exact absurd h (by simp)

/-- While there is work, some step is possible: nothing can deadlock. -/
theorem some_step_possible (w l : Nat) (hw : 0 < w) (s : State) (work : s.waiting ≠ [] ∨ s.running ≠ []) :
    ∃ t, Step w l s t := by
  obtain ⟨waiting, running⟩ := s
  cases running with
  | cons r rs => exact ⟨_, Step.finish w l r waiting [] rs⟩
  | nil =>
    cases waiting with
    | nil => simp at work
    | cons size rest =>
      exact ⟨_, Step.start w l size [] rest [] (DriverAdmission.no_deadlock w l 0 size hw)⟩

def measure (s : State) : Nat := 2 * s.waiting.length + s.running.length

/-- Every step brings the end closer. -/
theorem step_decreases {w l : Nat} {s t : State} (h : Step w l s t) : measure t < measure s := by
  cases h with
  | start size ahead behind running ok => simp [measure]; omega
  | finish size waiting before after => simp [measure]

/-- The state after `k` turns of the scheduler. -/
def after (next : State → State) : Nat → State → State
  | 0, s => s
  | k + 1, s => after next k (next s)

/-- A fair scheduler: `next` takes an enabled step whenever there is work. Then all work is done within `measure s`
    steps, so every admitted read ends. -/
theorem all_work_ends (w l : Nat) (next : State → State)
    (fair : ∀ s : State, s.waiting ≠ [] ∨ s.running ≠ [] → Step w l s (next s)) :
    ∀ n s, measure s ≤ n → ∃ k ≤ n, (after next k s).waiting = [] ∧ (after next k s).running = [] := by
  intro n
  induction n with
  | zero =>
    intro s h
    refine ⟨0, Nat.le_refl _, ?_⟩
    have hw : s.waiting.length = 0 := by unfold measure at h; omega
    have hr : s.running.length = 0 := by unfold measure at h; omega
    exact ⟨List.length_eq_zero_iff.mp hw, List.length_eq_zero_iff.mp hr⟩
  | succ n ih =>
    intro s h
    by_cases work : s.waiting ≠ [] ∨ s.running ≠ []
    · have smaller := step_decreases (fair s work)
      obtain ⟨k, hk, done⟩ := ih (next s) (by omega)
      exact ⟨k + 1, by omega, done⟩
    · simp only [not_or, not_not] at work
      exact ⟨0, Nat.zero_le _, work⟩

-- the fairness assumption can be met: a scheduler that takes a step whenever one exists
example : ∃ next : State → State, ∀ s : State, s.waiting ≠ [] ∨ s.running ≠ [] → Step 1 1 s (next s) := by
  classical
  have step : ∀ s : State, ∃ t, (s.waiting ≠ [] ∨ s.running ≠ []) → Step 1 1 s t := by
    intro s
    by_cases work : s.waiting ≠ [] ∨ s.running ≠ []
    · obtain ⟨t, h⟩ := some_step_possible 1 1 (by omega) s work
      exact ⟨t, fun _ => h⟩
    · exact ⟨s, fun h => absurd h work⟩
  exact ⟨fun s => (step s).choose, fun s => (step s).choose_spec⟩

end AetherVaultFormal.DriverProgress
