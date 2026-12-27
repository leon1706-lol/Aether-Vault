import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.lifecycle`: installed, active, running, switched off

The Driver is not installed, installed but inactive, or active. A background process may run only while it is active
and not switched off. Active is reached only by an explicit `enable`. `disable`, `uninstall` and `off` always stop the
process, and `start` is refused whenever it is not allowed (so no command, API call or login item can start it by
accident).
-/

namespace AetherVaultFormal.DriverLifecycle

inductive Phase
  | notInstalled
  | inactive
  | active
  deriving DecidableEq

structure State where
  phase : Phase
  running : Bool
  off : Bool
  deriving DecidableEq

inductive Event
  | install
  | enable
  | disable
  | uninstall
  | start
  | stop
  | crash
  | idleExit
  | switchOff
  | switchOn
  deriving DecidableEq

def init : State := ⟨.notInstalled, false, false⟩

def step (s : State) : Event → State
  | .install => if s.phase = .notInstalled then { s with phase := .inactive } else s
  | .enable => if s.phase = .inactive then { s with phase := .active } else s
  | .disable => if s.phase = .active then ⟨.inactive, false, s.off⟩ else s
  | .uninstall => ⟨.notInstalled, false, s.off⟩
  | .start => if s.phase = .active ∧ s.off = false then { s with running := true } else s
  | .stop => { s with running := false }
  | .crash => { s with running := false }
  | .idleExit => { s with running := false }
  | .switchOff => { s with off := true, running := false }
  | .switchOn => { s with off := false }

def run : State → List Event → State
  | s, [] => s
  | s, e :: es => run (step s e) es

/-- A running process implies active and not switched off. -/
def Inv (s : State) : Prop := s.running = true → s.phase = .active ∧ s.off = false

theorem init_inv : Inv init := by simp [Inv, init]

theorem step_inv (s : State) (e : Event) (h : Inv s) : Inv (step s e) := by
  unfold Inv at *
  cases e <;> simp only [step] <;> (try split_ifs) <;> simp_all

theorem run_inv (s : State) (es : List Event) (h : Inv s) : Inv (run s es) := by
  induction es generalizing s with
  | nil => exact h
  | cons e es ih => exact ih _ (step_inv s e h)

/-- A running process implies the Driver is active, from the start, whatever happened. -/
theorem running_implies_active (es : List Event) (h : (run init es).running = true) :
    (run init es).phase = .active ∧ (run init es).off = false :=
  run_inv init es init_inv h

/-- Active is reachable only through an explicit enable. -/
theorem active_needs_enable (s : State) (es : List Event) (hs : s.phase ≠ .active)
    (h : (run s es).phase = .active) : Event.enable ∈ es := by
  induction es generalizing s with
  | nil => simp [run] at h; exact absurd h hs
  | cons e es ih =>
    by_cases he : e = .enable
    · subst he; simp
    · by_cases hp : (step s e).phase = .active
      · exfalso
        cases e <;> simp only [step] at hp <;> (try split_ifs at hp) <;> simp_all
      · exact List.mem_cons_of_mem _ (ih (step s e) hp h)

/-- Disabling stops the process (in a state that obeys the invariant). -/
theorem disable_stops (s : State) (h : Inv s) : (step s .disable).running = false := by
  unfold Inv at h
  simp only [step]
  split_ifs with hp
  · rfl
  · cases hr : s.running
    · rfl
    · exact absurd (h hr).1 hp

theorem uninstall_stops (s : State) : (step s .uninstall).running = false := rfl

theorem switch_off_stops (s : State) : (step s .switchOff).running = false ∧ (step s .switchOff).off = true := ⟨rfl, rfl⟩

/-- While switched off, no event but the user's own `switchOn` can start the process. -/
theorem off_blocks_start (s : State) (h : s.off = true) : (step s .start).running = s.running := by
  simp [step, h]

/-- Nothing but `start` makes a stopped process run. -/
theorem only_start_starts (s : State) (e : Event) (hs : s.running = false) (h : (step s e).running = true) : e = .start := by
  cases e <;> simp only [step] at h <;> (try split_ifs at h) <;> simp_all

/-- Uninstalling always ends in a state with no process, whatever came before. -/
theorem uninstall_is_clean (s : State) : (step s .uninstall).phase = .notInstalled ∧ (step s .uninstall).running = false :=
  ⟨rfl, rfl⟩

example : (run init [.install, .enable, .start]).running = true := by decide
example : (run init [.install, .start]).running = false := by decide
example : (run init [.install, .enable, .switchOff, .start]).running = false := by decide

end AetherVaultFormal.DriverLifecycle
