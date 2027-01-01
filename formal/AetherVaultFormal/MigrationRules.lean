/-! Company rules for migrations: models `av_integrations.rules.organisation.region_allowed`, `verify_meets` and
`within`. What a rule needs to know and does not, it refuses. -/

namespace AetherVaultFormal.MigrationRules

def regionAllowed (allowed : Option (List String)) (region : Option String) : Bool :=
  match allowed, region with
  | none, _ => true
  | some _, none => false
  | some list, some r => list.contains r

/-- Levels of checking: 0 none, 1 sample, 2 full. -/
def verifyMeets (required : Option Nat) (actual : Option Nat) : Bool :=
  match required, actual with
  | none, _ => true
  | some _, none => false
  | some r, some a => r ≤ a

def within (limit : Option Nat) (value : Option Nat) : Bool :=
  match limit, value with
  | none, _ => true
  | some _, none => false
  | some l, some v => v ≤ l

theorem unknown_region_refused (list : List String) : regionAllowed (some list) none = false := rfl
theorem unknown_size_refused (l : Nat) : within (some l) none = false := rfl
theorem unchecked_refused (r : Nat) : verifyMeets (some r) none = false := rfl

end AetherVaultFormal.MigrationRules
