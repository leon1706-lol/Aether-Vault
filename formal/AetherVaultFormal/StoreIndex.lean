/-!
# `av_integrations.rules.plugins.index_verdict`: a client never goes back to an older index, nor takes an expired one
-/

namespace AetherVaultFormal.StoreIndex

inductive Verdict | ok | older | expired
  deriving DecidableEq, Repr

def verdict (serial seen expires now : Nat) : Verdict :=
  if serial < seen then .older
  else if expires ≤ now then .expired
  else .ok

/-- The serial a client remembers after being offered an index. -/
def step (now seen : Nat) (offer : Nat × Nat) : Nat :=
  if verdict offer.1 seen offer.2 now = .ok then offer.1 else seen

theorem ok_is_neither_older_nor_expired (serial seen expires now : Nat) (h : verdict serial seen expires now = .ok) :
    seen ≤ serial ∧ now < expires := by
  unfold verdict at h
  split at h
  · exact absurd h (by decide)
  · split at h
    · exact absurd h (by decide)
    · omega

theorem step_never_goes_back (now seen : Nat) (offer : Nat × Nat) : seen ≤ step now seen offer := by
  unfold step
  split
  · rename_i h
    exact (ok_is_neither_older_nor_expired _ _ _ _ h).1
  · exact Nat.le_refl _

/-- Over any sequence of offers the remembered serial only grows. -/
theorem never_goes_back (now seen : Nat) (offers : List (Nat × Nat)) : seen ≤ offers.foldl (step now) seen := by
  induction offers generalizing seen with
  | nil => exact Nat.le_refl _
  | cons offer rest ih => exact Nat.le_trans (step_never_goes_back now seen offer) (ih _)

end AetherVaultFormal.StoreIndex
