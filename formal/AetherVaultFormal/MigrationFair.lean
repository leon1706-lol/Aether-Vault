/-! Which waiting job a worker takes: models `av_integrations.rules.organisation.turn_key`. Projects take turns; inside a
project small jobs go first, but a job that has waited too long is only preceded by older ones. -/

namespace AetherVaultFormal.MigrationFair

structure Job where
  served : Nat   -- when the job's project last got a turn (0: never)
  created : Nat
  size : Nat

def overdue (now limit : Nat) (j : Job) : Bool := limit ≤ now - j.created

/-- Smaller sorts first: the project's last turn, overdue before not, then age for overdue jobs and size for others. -/
def key (now limit : Nat) (j : Job) : Nat × Nat × Nat × Nat :=
  if overdue now limit j then (j.served, 0, j.created, j.size) else (j.served, 1, j.size, j.created)

def before (a b : Nat × Nat × Nat × Nat) : Bool :=
  decide (a.1 < b.1) || (decide (a.1 = b.1) && (decide (a.2.1 < b.2.1) || (decide (a.2.1 = b.2.1) &&
    (decide (a.2.2.1 < b.2.2.1) || (decide (a.2.2.1 = b.2.2.1) && decide (a.2.2.2 < b.2.2.2))))))

/-- Within one turn of one project, only an older job can come before an overdue one: nothing new overtakes it,
so only finitely many jobs can ever be taken first. -/
theorem overdue_only_after_older (now limit : Nat) (a b : Job) (hb : overdue now limit b = true)
    (hs : a.served = b.served) (h : before (key now limit a) (key now limit b) = true) : a.created ≤ b.created := by
  unfold key at h
  rw [if_pos hb] at h
  cases ha : overdue now limit a <;> simp [ha, before, hs] at h
  omega

/-- A project that had its turn longer ago goes first, whatever its jobs look like. -/
theorem turns_first (now limit : Nat) (a b : Job) (h : a.served < b.served) :
    before (key now limit a) (key now limit b) = true := by
  cases ha : overdue now limit a <;> cases hb : overdue now limit b <;> simp [key, ha, hb, before, h]

end AetherVaultFormal.MigrationFair
