/-!
# `av_integrations.rules.organisation.may_approve` and `approval_holds`: nobody approves their own job under four eyes,
and a changed plan has no approval
-/

namespace AetherVaultFormal.MigrationApproval

def mayApprove (hasReview : Bool) (requester approver : Nat) (fourEyes : Bool) : Bool :=
  hasReview && !(fourEyes && requester == approver)

def approvalHolds (approved : Option Nat) (plan : Nat) : Bool := approved == some plan

theorem no_self_approval (r a : Nat) (h : mayApprove true r a true = true) : r ≠ a := by
  intro same
  subst same
  simp [mayApprove] at h

theorem without_review_never (r a : Nat) (four : Bool) : mayApprove false r a four = false := rfl

theorem a_changed_plan_loses_approval (old new : Nat) (changed : old ≠ new) : approvalHolds (some old) new = false := by
  simp [approvalHolds, changed]

end AetherVaultFormal.MigrationApproval
