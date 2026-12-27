import Mathlib.Data.List.Basic
import Mathlib.Order.Basic

/-!
# `av_driver.rules.capability`: what is available, and which protocol version two sides speak

Every layer (Driver, edition, repository, remote) allows a capability at a level: 0 not at all, 1 through a fallback, 2 fully.
The capability that is really available is the lowest level of all layers, so a fallback is never stronger than what is
supported. Two sides of the same major version speak the lower of their minor versions; the answer does not depend on the order.
-/

namespace AetherVaultFormal.DriverCapability

def top : Nat := 2

def effective : List Nat → Nat
  | [] => top
  | x :: xs => min x (effective xs)

theorem effective_le (layers : List Nat) : ∀ l ∈ layers, effective layers ≤ l := by
  induction layers with
  | nil => intro l h; simp at h
  | cons x xs ih =>
    intro l h
    simp only [effective]
    rcases List.mem_cons.mp h with rfl | h
    · exact Nat.min_le_left _ _
    · exact Nat.le_trans (Nat.min_le_right _ _) (ih l h)

theorem effective_le_top (layers : List Nat) : effective layers ≤ top := by
  induction layers with
  | nil => simp [effective]
  | cons x xs ih => exact Nat.le_trans (Nat.min_le_right _ _) ih

/-- A layer that allows nothing allows nothing for the whole. -/
theorem zero_layer_blocks (layers : List Nat) (h : 0 ∈ layers) : effective layers = 0 :=
  Nat.le_zero.mp (effective_le layers 0 h)

/-- Full support needs every layer to give full support. -/
theorem full_needs_all (layers : List Nat) (h : effective layers = top) : ∀ l ∈ layers, top ≤ l := by
  intro l hl
  have := effective_le layers l hl
  omega

def negotiate (a b : Nat × Nat) : Option (Nat × Nat) :=
  if a.1 = b.1 then some (a.1, min a.2 b.2) else none

theorem negotiate_comm (a b : Nat × Nat) : negotiate a b = negotiate b a := by
  obtain ⟨a1, a2⟩ := a
  obtain ⟨b1, b2⟩ := b
  unfold negotiate
  by_cases h : a1 = b1
  · subst h
    simp [Nat.min_comm]
  · simp [h, Ne.symm h]

theorem negotiate_le (a b c : Nat × Nat) (h : negotiate a b = some c) : c.2 ≤ a.2 ∧ c.2 ≤ b.2 := by
  unfold negotiate at h
  by_cases h1 : a.1 = b.1
  · simp only [h1, ↓reduceIte, Option.some.injEq] at h
    subst h
    exact ⟨Nat.min_le_left a.2 b.2, Nat.min_le_right a.2 b.2⟩
  · simp [h1] at h

theorem negotiate_major (a b c : Nat × Nat) (h : negotiate a b = some c) : c.1 = a.1 ∧ c.1 = b.1 := by
  unfold negotiate at h
  by_cases h1 : a.1 = b.1
  · simp only [h1, ↓reduceIte, Option.some.injEq] at h
    subst h
    exact ⟨h1.symm ▸ rfl, rfl⟩
  · simp [h1] at h

example : effective [2, 1, 2] = 1 := by decide
example : effective [] = 2 := by decide
example : negotiate (1, 3) (1, 5) = some (1, 3) := by decide
example : negotiate (1, 3) (2, 0) = none := by decide

end AetherVaultFormal.DriverCapability
