import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.retry`: bounded retrying

The waits between tries double up to a cap, there are at most `attempts - 1` of them, and together they never exceed the
total time allowed. A rejected credential or a missing object is never tried again.
-/

namespace AetherVaultFormal.DriverRetry

def retryable (status : Nat) : Bool := [0, 408, 429, 500, 502, 503, 504].contains status

def ceiling (base cap n : Nat) : Nat := min cap (base * 2 ^ n)

def go (base cap total : Nat) : Nat → Nat → Nat → List Nat
  | _, _, 0 => []
  | n, spent, f + 1 =>
    if spent + ceiling base cap n ≤ total then ceiling base cap n :: go base cap total (n + 1) (spent + ceiling base cap n) f
    else []

def schedule (attempts base cap total : Nat) : List Nat := go base cap total 0 0 (attempts - 1)

theorem auth_never_retried : retryable 401 = false ∧ retryable 403 = false ∧ retryable 404 = false := by decide

theorem length_le (base cap total : Nat) : ∀ f n spent, (go base cap total n spent f).length ≤ f := by
  intro f
  induction f with
  | zero => intro n spent; simp [go]
  | succ f ih =>
    intro n spent
    unfold go
    split
    · simp only [List.length_cons]; have := ih (n + 1) (spent + ceiling base cap n); omega
    · simp

theorem sum_le (base cap total : Nat) : ∀ f n spent, spent ≤ total → spent + (go base cap total n spent f).sum ≤ total := by
  intro f
  induction f with
  | zero => intro n spent h; simpa [go] using h
  | succ f ih =>
    intro n spent h
    unfold go
    split
    · rename_i hle
      simp only [List.sum_cons]
      have := ih (n + 1) (spent + ceiling base cap n) hle
      omega
    · simpa using h

theorem each_le_cap (base cap total : Nat) : ∀ f n spent, ∀ w ∈ go base cap total n spent f, w ≤ cap := by
  intro f
  induction f with
  | zero => intro n spent w hw; simp [go] at hw
  | succ f ih =>
    intro n spent w hw
    unfold go at hw
    split at hw
    · rcases List.mem_cons.mp hw with h | h
      · rw [h]; exact Nat.min_le_left _ _
      · exact ih _ _ w h
    · simp at hw

theorem schedule_bounded (attempts base cap total : Nat) :
    (schedule attempts base cap total).length < max attempts 1 ∧ (schedule attempts base cap total).sum ≤ total := by
  refine ⟨?_, ?_⟩
  · have := length_le base cap total (attempts - 1) 0 0
    unfold schedule; omega
  · have := sum_le base cap total (attempts - 1) 0 0 (Nat.zero_le _)
    unfold schedule; omega

example : schedule 5 250 8000 60000 = [250, 500, 1000, 2000] := by decide
example : schedule 5 250 8000 1000 = [250, 500] := by decide
example : schedule 1 250 8000 1000 = [] := by decide

end AetherVaultFormal.DriverRetry
