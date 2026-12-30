import Mathlib.Data.List.Basic
import Mathlib.Data.List.Nodup

/-!
# `core._EXIT_CODES`: the error-code to exit-code table is a function and an injection
-/

namespace AetherVaultFormal.ExitCodes

def table : List (String × Nat) :=
  [("not_a_repo", 10), ("nothing_to_commit", 11), ("auth_failed", 12), ("unreachable_queued", 13),
   ("merge_conflict", 14), ("validation", 15), ("policy_denied", 16), ("budget_exhausted", 17), ("frozen", 18),
   ("review_required", 19), ("scope_denied", 20), ("login_required", 21), ("tenant_denied", 22),
   ("plan_required", 23), ("account_locked", 24), ("format_unsupported", 25), ("integrity_failed", 26),
   ("edition_required", 27), ("driver_required", 28), ("mount_failed", 29),
   ("migration_incomplete", 30), ("plugin_refused", 31)]

/-- `_EXIT_CODES.get(code, EXIT_VALIDATION)`. -/
def exitCode (name : String) : Nat :=
  match table.lookup name with
  | some c => c
  | none => 15

theorem names_distinct : (table.map Prod.fst).Nodup := by decide

theorem codes_injective : (table.map Prod.snd).Nodup := by decide

theorem codes_in_range : ∀ p ∈ table, 10 ≤ p.2 ∧ p.2 ≤ 31 := by decide

theorem codes_contiguous : (table.map Prod.snd) = List.range' 10 22 := by decide

theorem name_code_roundtrip : ∀ p ∈ table, exitCode p.1 = p.2 := by decide

theorem unknown_code_is_validation : exitCode "no_such_code" = 15 := by decide

end AetherVaultFormal.ExitCodes
