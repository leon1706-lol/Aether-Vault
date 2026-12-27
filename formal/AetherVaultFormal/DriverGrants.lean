import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.grants`: shared cache without shared rights

A cached object may be read by a scope (registry, account, project) only through a grant of that scope for that object that
has not expired. What other scopes hold changes nothing for this one; revoking a scope removes all of its rights at once.
-/

namespace AetherVaultFormal.DriverGrants

abbrev Grant := Nat × Nat × Nat

def allowed (gs : List Grant) (scope digest now : Nat) : Bool :=
  gs.any fun g => g.1 == scope && g.2.1 == digest && decide (now < g.2.2)

def revoke (gs : List Grant) (scope : Nat) : List Grant := gs.filter fun g => g.1 != scope

def expire (gs : List Grant) (now : Nat) : List Grant := gs.filter fun g => decide (now < g.2.2)

/-- Non-interference: grants of other scopes never change what this scope may read. -/
theorem other_scopes_irrelevant (gs extra : List Grant) (scope digest now : Nat) (h : ∀ g ∈ extra, g.1 ≠ scope) :
    allowed (gs ++ extra) scope digest now = allowed gs scope digest now := by
  have hx : allowed extra scope digest now = false := by
    unfold allowed
    rw [List.any_eq_false]
    intro g hg
    have := h g hg
    simp [this]
  unfold allowed at *
  rw [List.any_append, hx, Bool.or_false]

theorem revoke_removes_all (gs : List Grant) (scope digest now : Nat) : allowed (revoke gs scope) scope digest now = false := by
  simp only [allowed, revoke, List.any_eq_false, List.mem_filter]
  intro g ⟨_, hg⟩
  simp at hg
  simp [hg]

theorem expired_never_allowed (gs : List Grant) (scope digest now : Nat) (h : ∀ g ∈ gs, g.2.2 ≤ now) : allowed gs scope digest now = false := by
  simp only [allowed, List.any_eq_false]
  intro g hg
  have := h g hg
  simp
  intro _ _; omega

theorem expire_keeps_rights (gs : List Grant) (scope digest now : Nat) : allowed (expire gs now) scope digest now = allowed gs scope digest now := by
  simp only [allowed, expire]
  induction gs with
  | nil => simp
  | cons g gs ih =>
    by_cases hg : now < g.2.2
    · simp [hg, ih]
    · simp [hg, ih]

theorem revoke_keeps_others (gs : List Grant) (scope other digest now : Nat) (h : other ≠ scope) :
    allowed (revoke gs scope) other digest now = allowed gs other digest now := by
  simp only [allowed, revoke]
  induction gs with
  | nil => simp
  | cons g gs ih =>
    by_cases hg : g.1 = scope
    · simp [hg, ih, Ne.symm h]
    · simp [hg, ih]

example : allowed [(1, 7, 100)] 1 7 50 = true := by decide
example : allowed [(1, 7, 100)] 2 7 50 = false := by decide
example : allowed [(1, 7, 100)] 1 7 100 = false := by decide

end AetherVaultFormal.DriverGrants
