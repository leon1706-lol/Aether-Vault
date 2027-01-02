/-!
# `av_integrations.rules.organisation.lease`: a live job has one holder, and only an expired lease changes hands
-/

namespace AetherVaultFormal.MigrationLease

inductive Verdict | take | renew | refuse
  deriving DecidableEq, Repr, Inhabited

def lease (holder : Option Nat) (expires worker now : Nat) : Verdict :=
  match holder with
  | none => .take
  | some h => if expires ≤ now then .take else if h = worker then .renew else .refuse

theorem live_lease_refuses_others (h w expires now : Nat) (live : now < expires) (other : h ≠ w) :
    lease (some h) expires w now = .refuse := by
  simp [lease, Nat.not_le.mpr live, other]

theorem at_most_one_worker (h a b expires now : Nat) (live : now < expires)
    (ha : lease (some h) expires a now ≠ .refuse) (hb : lease (some h) expires b now ≠ .refuse) : a = b := by
  have only : ∀ w, lease (some h) expires w now ≠ .refuse → h = w := by
    intro w hw
    by_cases same : h = w
    · exact same
    · exact absurd (live_lease_refuses_others h w expires now live same) hw
  exact (only a ha).symm.trans (only b hb)

end AetherVaultFormal.MigrationLease
