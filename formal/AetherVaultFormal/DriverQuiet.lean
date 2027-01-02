/-!
# `av_engine.quiet_rules`: quiet mode only ever lowers limits
-/

namespace AetherVaultFormal.DriverQuiet

inductive Mode | auto | on | off deriving DecidableEq

def hold : Nat := 60

def effective (mode : Mode) (until_ now : Nat) : Mode :=
  if mode = .on ∧ until_ ≠ 0 ∧ until_ ≤ now then .auto else mode

def seen (triggered : Bool) (now last : Nat) : Nat := if triggered then now else last

def quiet (mode : Mode) (until_ now : Nat) (triggered : Bool) (last : Nat) : Bool :=
  match effective mode until_ now with
  | .off => false
  | .on => true
  | .auto => triggered || (decide (0 < last) && decide (now - last < hold))

structure Limits where
  prefetch : Nat
  memory : Nat
  idleAfter : Nat

def limits (quietNow : Bool) (l : Limits) (mounts : Nat) : Limits :=
  if quietNow then ⟨0, 0, if mounts = 0 then 0 else l.idleAfter⟩ else l

theorem off_is_never_quiet (u n l : Nat) (t : Bool) : quiet .off u n t l = false := by
  simp [quiet, effective]

theorem on_is_quiet (u n l : Nat) (t : Bool) (running : u = 0 ∨ n < u) : quiet .on u n t l = true := by
  have : ¬(u ≠ 0 ∧ u ≤ n) := by omega
  simp [quiet, effective, this]

theorem expired_on_is_auto (u n l : Nat) (t : Bool) (u0 : u ≠ 0) (over : u ≤ n) :
    quiet .on u n t l = quiet .auto u n t l := by
  simp [quiet, effective, u0, over]

/-- A trigger keeps quiet on for the hold time and no longer. -/
theorem ends_after_hold (u n l : Nat) (gone : l + hold ≤ n) : quiet .auto u n false l = false := by
  have : ¬ n - l < hold := by simp only [hold] at *; omega
  simp [quiet, effective, this]

/-- Quiet never raises a limit. -/
theorem only_lowers (q : Bool) (l : Limits) (mounts : Nat) :
    (limits q l mounts).prefetch ≤ l.prefetch ∧ (limits q l mounts).memory ≤ l.memory ∧
      (limits q l mounts).idleAfter ≤ l.idleAfter := by
  cases q <;> simp [limits] <;> split <;> omega

/-- A mounted folder is never ended early by quiet. -/
theorem mounted_stays (q : Bool) (l : Limits) (mounts : Nat) (some_ : 0 < mounts) :
    (limits q l mounts).idleAfter = l.idleAfter := by
  have : mounts ≠ 0 := by omega
  cases q <;> simp [limits, this]

example : quiet .auto 0 100 true 100 = true := by decide

end AetherVaultFormal.DriverQuiet
