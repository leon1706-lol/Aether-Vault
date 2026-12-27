import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.bandwidth`: a rate limit that cannot be exceeded

A bucket holds at most `burst` bytes and gains `rate` bytes per millisecond. A request is granted whole or not at all.
Over any run the bytes granted never exceed what the bucket held at the start plus what time added: that is
`rate × time + burst`.
-/

namespace AetherVaultFormal.DriverBandwidth

inductive Ev
  | tick (ms : Nat)
  | take (n : Nat)

def step (burst rate tokens : Nat) : Ev → Nat × Nat
  | .tick ms => (min burst (tokens + rate * ms), 0)
  | .take n => if n ≤ tokens then (tokens - n, n) else (tokens, 0)

def run (burst rate : Nat) : Nat → Nat → List Ev → Nat × Nat
  | t, g, [] => (t, g)
  | t, g, e :: es => run burst rate (step burst rate t e).1 (g + (step burst rate t e).2) es

def elapsed : List Ev → Nat
  | [] => 0
  | .tick ms :: es => ms + elapsed es
  | .take _ :: es => elapsed es

theorem granted_bounded (burst rate : Nat) : ∀ (es : List Ev) t g,
    (run burst rate t g es).1 + (run burst rate t g es).2 ≤ t + g + rate * elapsed es := by
  intro es
  induction es with
  | nil => intro t g; simp [run, elapsed]
  | cons e es ih =>
    intro t g
    have h := ih (step burst rate t e).1 (g + (step burst rate t e).2)
    simp only [run]
    cases e with
    | tick ms =>
      simp only [step, elapsed] at h ⊢
      have : min burst (t + rate * ms) ≤ t + rate * ms := Nat.min_le_right _ _
      rw [Nat.mul_add]
      omega
    | take n =>
      by_cases hn : n ≤ t
      · simp only [step, elapsed, hn, ite_true] at h ⊢
        omega
      · simp only [step, elapsed, hn, ite_false] at h ⊢
        omega

theorem tokens_le_burst (burst rate : Nat) : ∀ (es : List Ev) t g, t ≤ burst → (run burst rate t g es).1 ≤ burst := by
  intro es
  induction es with
  | nil => intro t g h; simpa [run] using h
  | cons e es ih =>
    intro t g h
    simp only [run]
    apply ih
    cases e with
    | tick ms => exact Nat.min_le_left _ _
    | take n => simp only [step]; split <;> omega

theorem granted_from_full (burst rate : Nat) (es : List Ev) : (run burst rate burst 0 es).2 ≤ burst + rate * elapsed es := by
  have := granted_bounded burst rate es burst 0
  omega

example : run 100 2 100 0 [.take 60, .take 60, .tick 10, .take 60] = (0, 120) := by decide

end AetherVaultFormal.DriverBandwidth
