import Mathlib.Data.List.Basic
import Mathlib.Order.MinMax
import Mathlib.Order.Basic

/-!
# `domains.quant._longest_below_peak`
-/

namespace AetherVaultFormal.QuantStats

/-- Longest run of points strictly below the running peak. -/
def go (peak : Int) (run best : Nat) : List Int → Nat
  | [] => best
  | x :: xs =>
    let p := max peak x
    if x < p then go p (run + 1) (if best < run + 1 then run + 1 else best) xs
    else go p 0 best xs

def longestBelowPeak : List Int → Nat
  | [] => 0
  | x :: xs => go x 0 0 xs

theorem go_le (xs : List Int) : ∀ (peak : Int) (run best : Nat), run ≤ best → go peak run best xs ≤ best + xs.length := by
  induction xs with
  | nil => intro p r b h; simp [go]
  | cons x xs ih =>
    intro p r b h
    unfold go
    by_cases hx : x < max p x
    · simp only [hx, if_true]
      have := ih (max p x) (r + 1) (if b < r + 1 then r + 1 else b) (by split_ifs <;> omega)
      simp only [List.length_cons]
      split_ifs at this ⊢ <;> omega
    · simp only [hx, if_false]
      have := ih (max p x) 0 b (by omega)
      simp only [List.length_cons]; omega

theorem longest_below_peak_le_len (l : List Int) : longestBelowPeak l ≤ l.length := by
  cases l with
  | nil => simp [longestBelowPeak]
  | cons x xs =>
    have := go_le xs x 0 0 (Nat.le_refl 0)
    simp only [longestBelowPeak, List.length_cons]; omega

theorem go_zero_of_sorted (xs : List Int) : ∀ (peak : Int), (∀ y ∈ xs, peak ≤ y) → xs.Pairwise (· ≤ ·) → go peak 0 0 xs = 0 := by
  induction xs with
  | nil => intro p _ _; simp [go]
  | cons x xs ih =>
    intro p hp hs
    have hpx : p ≤ x := hp x (List.mem_cons_self ..)
    have hmax : max p x = x := max_eq_right hpx
    unfold go
    simp only [hmax, lt_irrefl, if_false]
    exact ih x (fun y hy => (List.pairwise_cons.mp hs).1 y hy) (List.pairwise_cons.mp hs).2

/-- A non-decreasing curve is never below its peak. -/
theorem longest_zero_on_monotone (l : List Int) (h : l.Pairwise (· ≤ ·)) : longestBelowPeak l = 0 := by
  cases l with
  | nil => rfl
  | cons x xs =>
    exact go_zero_of_sorted xs x (List.pairwise_cons.mp h).1 (List.pairwise_cons.mp h).2

end AetherVaultFormal.QuantStats
