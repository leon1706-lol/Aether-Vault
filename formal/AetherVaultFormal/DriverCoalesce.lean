import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.coalesce`: one transfer for many readers

State of one piece: how many readers wait, and whether its transfer runs. A transfer starts for the first reader only, is
cancelled only when the last reader leaves, and its result goes to every waiting reader exactly once.
-/

namespace AetherVaultFormal.DriverCoalesce

inductive Ev
  | join
  | leave
  | finish
  deriving DecidableEq

inductive Fx
  | none
  | start
  | cancel
  | deliver
  deriving DecidableEq

structure St where
  waiters : Nat
  running : Bool
  deriving DecidableEq

def init : St := ⟨0, false⟩

def step (s : St) : Ev → St × Fx
  | .join => (⟨s.waiters + 1, true⟩, if s.running then .none else .start)
  | .leave =>
    if s.waiters = 0 then (s, .none)
    else if s.waiters = 1 then (⟨0, false⟩, .cancel)
    else (⟨s.waiters - 1, true⟩, .none)
  | .finish => if s.running then (⟨0, false⟩, .deliver) else (s, .none)

/-- Running exactly when somebody waits. -/
def Inv (s : St) : Prop := s.running = true ↔ 0 < s.waiters

theorem init_inv : Inv init := by simp [Inv, init]

theorem step_inv (s : St) (e : Ev) (h : Inv s) : Inv (step s e).1 := by
  unfold Inv at *
  cases e <;> simp only [step]
  · simp
  · split_ifs <;> simp_all
    omega
  · split_ifs <;> simp_all

/-- A transfer is started only when none ran, so there is never a second one for the same piece. -/
theorem start_only_when_idle (s : St) (e : Ev) (h : (step s e).2 = Fx.start) : s.running = false := by
  cases e <;> simp only [step] at h
  · split at h <;> simp_all
  · split_ifs at h
  · split at h <;> simp_all

/-- A transfer is cancelled only when no waiter is left. -/
theorem cancel_only_when_empty (s : St) (e : Ev) (h : (step s e).2 = Fx.cancel) : (step s e).1.waiters = 0 := by
  cases e <;> simp only [step] at h ⊢
  · split at h <;> simp_all
  · split_ifs at h ⊢; simp_all
  · split at h <;> simp_all

/-- The result goes to all waiters and leaves nobody waiting. -/
theorem deliver_clears (s : St) (e : Ev) (h : (step s e).2 = Fx.deliver) : (step s e).1.waiters = 0 ∧ s.running = true := by
  cases e <;> simp only [step] at h ⊢
  · split at h <;> simp_all
  · split_ifs at h
  · split at h <;> simp_all

example : (step ⟨0, false⟩ .join).2 = .start := by decide
example : (step ⟨1, true⟩ .join).2 = .none := by decide
example : (step ⟨1, true⟩ .leave).2 = .cancel := by decide

end AetherVaultFormal.DriverCoalesce
