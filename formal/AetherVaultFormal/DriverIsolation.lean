import AetherVaultFormal.DriverGrants

/-!
# Whole system: what one scope can observe

A scope (a user, agent, workload or peer) asks for a digest. It gets the bytes only with a right to that digest, and
"not allowed" and "not here" are the same answer. So the answer cannot depend on anything the scope has no right to.
-/

namespace AetherVaultFormal.DriverIsolation

def answer (gs : List DriverGrants.Grant) (cache : Nat → Option (List Nat)) (scope digest now : Nat) : Option (List Nat) :=
  if DriverGrants.allowed gs scope digest now = true then cache digest else none

theorem not_allowed_looks_like_not_here (gs : List DriverGrants.Grant) (cache : Nat → Option (List Nat)) (scope digest now : Nat)
    (h : DriverGrants.allowed gs scope digest now = false) :
    answer gs cache scope digest now = answer gs (fun _ => none) scope digest now := by
  simp [answer, h]

/-- Non-interference: two machines that agree on this scope's grants and on the objects it may read answer alike,
    whatever else they hold. -/
theorem non_interference (gs hs : List DriverGrants.Grant) (a b : Nat → Option (List Nat)) (scope digest now : Nat)
    (rights : DriverGrants.allowed gs scope digest now = DriverGrants.allowed hs scope digest now)
    (objects : DriverGrants.allowed gs scope digest now = true → a digest = b digest) :
    answer gs a scope digest now = answer hs b scope digest now := by
  unfold answer
  rw [← rights]
  split
  · rename_i ok
    exact objects ok
  · rfl

/-- Grants of other scopes change nothing. -/
theorem others_grants_are_invisible (gs extra : List DriverGrants.Grant) (cache : Nat → Option (List Nat)) (scope digest now : Nat)
    (h : ∀ g ∈ extra, g.1 ≠ scope) : answer (gs ++ extra) cache scope digest now = answer gs cache scope digest now := by
  unfold answer
  rw [DriverGrants.other_scopes_irrelevant gs extra scope digest now h]

-- one scope may read, another may not
example : answer [(1, 5, 10)] (fun _ => some [9]) 1 5 0 = some [9] ∧ answer [(1, 5, 10)] (fun _ => some [9]) 2 5 0 = none := by decide

end AetherVaultFormal.DriverIsolation
