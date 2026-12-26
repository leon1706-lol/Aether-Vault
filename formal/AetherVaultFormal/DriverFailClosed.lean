import Mathlib.Data.List.Basic

/-!
# Whole system: any failing or missing check leads to an error

A request passes the hash, grant, policy and version checks. A check that did not run is `none` and counts as failed.
-/

namespace AetherVaultFormal.DriverFailClosed

structure Checks where
  hash : Option Bool
  grant : Option Bool
  policy : Option Bool
  version : Option Bool

def passed (c : Option Bool) : Bool := c == some true

def serve (c : Checks) (data : List Nat) : Except Unit (List Nat) :=
  if passed c.hash && passed c.grant && passed c.policy && passed c.version then .ok data else .error ()

theorem data_needs_every_check (c : Checks) (data out : List Nat) (h : serve c data = .ok out) :
    c.hash = some true ∧ c.grant = some true ∧ c.policy = some true ∧ c.version = some true ∧ out = data := by
  unfold serve at h
  split at h
  · rename_i ok
    simp [passed, Bool.and_eq_true] at ok
    exact ⟨ok.1.1.1, ok.1.1.2, ok.1.2, ok.2, (Except.ok.inj h).symm⟩
  · simp at h

theorem a_missing_check_is_an_error (c : Checks) (data : List Nat)
    (h : c.hash = none ∨ c.grant = none ∨ c.policy = none ∨ c.version = none) : serve c data = .error () := by
  unfold serve
  rcases h with h | h | h | h <;> simp [passed, h]

theorem a_failed_check_is_an_error (c : Checks) (data : List Nat)
    (h : c.hash = some false ∨ c.grant = some false ∨ c.policy = some false ∨ c.version = some false) :
    serve c data = .error () := by
  unfold serve
  rcases h with h | h | h | h <;> simp [passed, h]

-- data is served when every check passes, so "needs every check" is not about an empty case
example : serve ⟨some true, some true, some true, some true⟩ [1, 2] = .ok [1, 2] := by rfl

end AetherVaultFormal.DriverFailClosed
