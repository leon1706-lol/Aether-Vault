/-!
# `av_driver.rules.mountstate`: unmounting

States 0 active, 1 draining, 2 unmounted. A read can start only while active. Unmounting an overlay with changes needs an explicit
discard. A draining mount ends when no read runs, or when the deadline has passed (the running reads then fail).
-/

namespace AetherVaultFormal.DriverUnmount

def mayStartRead (s : Nat) : Bool := decide (s = 0)

def beginUnmount (s : Nat) (dirty discard : Bool) : Nat :=
  if s = 0 && (!dirty || discard) then 1 else s

def finish (s running : Nat) (deadline : Bool) : Nat × Nat :=
  if s ≠ 1 then (s, running) else if running = 0 || deadline then (2, 0) else (s, running)

theorem no_read_after_begin (s : Nat) (d x : Bool) (h : beginUnmount s d x ≠ s) : mayStartRead (beginUnmount s d x) = false := by
  unfold beginUnmount at *; split at h <;> simp_all [mayStartRead]

theorem draining_never_reads : mayStartRead 1 = false := by decide
theorem unmounted_never_reads : mayStartRead 2 = false := by decide

theorem dirty_needs_discard (s : Nat) : beginUnmount s true false = s := by
  unfold beginUnmount; split <;> simp_all

theorem unmounted_means_no_reads (s r : Nat) (d : Bool) : (finish s r d).1 = 2 → s ≠ 1 ∨ (finish s r d).2 = 0 := by
  unfold finish; by_cases h1 : s ≠ 1 <;> by_cases h2 : (decide (r = 0) || d) = true <;> simp_all

theorem deadline_ends_it (r : Nat) : finish 1 r true = (2, 0) := by simp [finish]
theorem idle_ends_it (d : Bool) : finish 1 0 d = (2, 0) := by simp [finish]

example : beginUnmount 0 true true = 1 := by decide
example : finish 1 3 false = (1, 3) := by decide

end AetherVaultFormal.DriverUnmount
