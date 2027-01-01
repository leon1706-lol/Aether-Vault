/-! Old access rights to AV roles: models `av_integrations.rules.organisation.suggest_role`. A suggestion never grants more
than the source did, and never something the admin applying it could not grant. -/

namespace AetherVaultFormal.PermissionMap

/-- Levels: 0 none or unknown-to-grant, 1 read, 2 write, 3 maintain, 4 admin. -/
def roleOf : Nat → Option String
  | 0 => none
  | 1 => some "reader"
  | 2 => some "trainer"
  | 3 => some "maintainer"
  | _ => some "admin"

/-- The highest level at or below `level` whose role the admin may grant; 0 when there is none. -/
def suggestLevel (grantable : Nat → Bool) : Nat → Nat
  | 0 => 0
  | n + 1 => if grantable (n + 1) then n + 1 else suggestLevel grantable n

/-- A level above 4 is treated as 4: there is no role above admin. -/
def suggest (grantable : Nat → Bool) (level : Nat) : Nat := suggestLevel grantable (min level 4)

/-- Never more access than before. -/
theorem never_more (grantable : Nat → Bool) : ∀ level, suggestLevel grantable level ≤ level := by
  intro level
  induction level with
  | zero => exact Nat.le_refl 0
  | succ n ih =>
    simp only [suggestLevel]
    split
    · exact Nat.le_refl _
    · exact Nat.le_succ_of_le ih

/-- Never more than the admin holds. -/
theorem only_grantable (grantable : Nat → Bool) : ∀ level,
    suggestLevel grantable level = 0 ∨ grantable (suggestLevel grantable level) = true := by
  intro level
  induction level with
  | zero => exact Or.inl rfl
  | succ n ih =>
    simp only [suggestLevel]
    split
    · rename_i h; exact Or.inr h
    · exact ih

theorem suggest_never_more (grantable : Nat → Bool) (level : Nat) : suggest grantable level ≤ level :=
  Nat.le_trans (never_more grantable _) (Nat.min_le_left _ _)

end AetherVaultFormal.PermissionMap
