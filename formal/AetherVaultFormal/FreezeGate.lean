import Mathlib.Data.List.Basic

/-!
# `freeze_gate.frozen_blocks`: a freeze blocks promotions and self-edits, nothing else
-/

namespace AetherVaultFormal.FreezeGate

inductive Action | promote | selfEdit | rollback | read | other
  deriving DecidableEq

def frozenBlocks (frozen : Bool) : Action → Bool
  | .promote => frozen
  | .selfEdit => frozen
  | _ => false

theorem frozen_blocks_promotion : frozenBlocks true .promote = true := rfl
theorem frozen_blocks_self_edit : frozenBlocks true .selfEdit = true := rfl

theorem unfrozen_never_blocks (a : Action) : frozenBlocks false a = false := by
  cases a <;> rfl

theorem reads_never_blocked (f : Bool) : frozenBlocks f .read = false := rfl
theorem rollback_never_blocked (f : Bool) : frozenBlocks f .rollback = false := rfl

theorem blocked_implies_frozen (f : Bool) (a : Action) (h : frozenBlocks f a = true) : f = true := by
  cases a <;> simp_all [frozenBlocks]

end AetherVaultFormal.FreezeGate
