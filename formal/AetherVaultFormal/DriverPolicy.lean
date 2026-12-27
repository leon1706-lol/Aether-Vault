/-!
# `av_driver.rules.policy`: company rules on a mount

A company rule can only tighten: the limit in force is never above either side's, and a refusal wins.
-/

namespace AetherVaultFormal.DriverPolicy

def limit (l company : Option Nat) : Option Nat :=
  match l, company with
  | none, c => c
  | x, none => x
  | some a, some b => some (Nat.min a b)

def allows (modes : Option (List Nat)) (mode : Nat) (signedOnly signed : Bool) : Bool :=
  (match modes with | none => true | some m => m.contains mode) && (signed || !signedOnly)

theorem the_limit_is_at_most_each_side (a b r : Nat) (h : limit (some a) (some b) = some r) : r ≤ a ∧ r ≤ b := by
  simp only [limit, Option.some.injEq] at h
  subst h
  exact ⟨Nat.min_le_left a b, Nat.min_le_right a b⟩

theorem a_limit_of_one_side_stands (a : Option Nat) : limit a none = a ∧ limit none a = a := by
  cases a <;> simp [limit]

theorem a_set_limit_is_never_dropped (a : Nat) (c : Option Nat) : limit (some a) c ≠ none ∧ limit c (some a) ≠ none := by
  cases c <;> simp [limit]

theorem a_mode_the_company_does_not_name_is_refused (m : List Nat) (mode : Nat) (so s : Bool) (h : mode ∉ m) :
    allows (some m) mode so s = false := by
  simp [allows, h]

theorem unsigned_is_refused_when_signatures_are_required (modes : Option (List Nat)) (mode : Nat) :
    allows modes mode true false = false := by
  simp [allows]

example : limit (some 5) (some 3) = some 3 ∧ allows (some [0]) 0 true true = true := by decide

end AetherVaultFormal.DriverPolicy
