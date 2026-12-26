/-!
# `av_driver.rules.safemode`

Repeated crashes lead to safe mode, safe mode allows no optional part, and only the user leaves it. The watchdog acts only
on a runtime that is gone or has not moved for eight checks, and never while nothing is mounted.
-/

namespace AetherVaultFormal.DriverSafeMode

structure State where
  safe : Bool := false
  crashes : List Nat := []
deriving Repr

def recent (now : Nat) (l : List Nat) : List Nat := l.filter (fun t => decide (now - t < 600)) ++ [now]

def crash (s : State) (now : Nat) : State := ⟨s.safe || decide (3 ≤ (recent now s.crashes).length), recent now s.crashes⟩

def leave (_ : State) : State := {}

inductive Event
  | crashed (now : Nat)
  | userLeaves

def step (s : State) : Event → State
  | .crashed now => crash s now
  | .userLeaves => leave s

/-- 0 write, 1 gpu, 2 kernel, 3 peer, 4 fabric, 5 learning, 6 writeback; anything else is reading. -/
def allowed (part : Nat) (safe : Bool) : Bool := !safe || decide (7 ≤ part)

theorem only_the_user_leaves (s : State) (e : Event) (h : s.safe = true) (he : e ≠ .userLeaves) : (step s e).safe = true := by
  cases e with
  | crashed now => simp [step, crash, h]
  | userLeaves => exact absurd rfl he

theorem three_crashes_in_ten_minutes (a b c : Nat) (hab : a ≤ b) (hbc : b ≤ c) (h : c - a < 600) :
    (crash (crash (crash {} a) b) c).safe = true := by
  have h1 : b - a < 600 := by omega
  have h2 : c - b < 600 := by omega
  simp [crash, recent, h, h1, h2]

theorem safe_mode_allows_no_optional_part (part : Nat) (h : part < 7) : allowed part true = false := by
  simp [allowed]
  omega

theorem reading_is_always_allowed (safe : Bool) : allowed 7 safe = true := by simp [allowed]

inductive Watch | wait | release | finish
deriving Repr, DecidableEq

def watch (alive : Bool) (unchanged mounts : Nat) : Watch :=
  if mounts = 0 then .finish
  else if !alive || decide (8 ≤ unchanged) then .release
  else .wait

theorem a_moving_runtime_is_left_alone (unchanged mounts : Nat) (h : unchanged < 8) (m : mounts ≠ 0) :
    watch true unchanged mounts = .wait := by
  unfold watch
  rw [if_neg m, if_neg]
  simp
  omega

theorem a_dead_runtime_is_released (unchanged mounts : Nat) (m : mounts ≠ 0) : watch false unchanged mounts = .release := by
  simp [watch, m]

theorem no_mounts_no_watchdog (alive : Bool) (unchanged : Nat) : watch alive unchanged 0 = .finish := by simp [watch]

example : (crash (crash (crash {} 0) 1) 2).safe = true := by decide

end AetherVaultFormal.DriverSafeMode
