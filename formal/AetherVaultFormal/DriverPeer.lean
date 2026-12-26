/-!
# `av_driver.rules.peer`: what a neighbour may get, and where a peer server may listen
-/

namespace AetherVaultFormal.DriverPeer

def mayAnswer (paired revoked shared inProject : Bool) : Bool := paired && !revoked && shared && inProject

def mayListen (priv loopback unspecified : Bool) : Bool := (priv || loopback) && !unspecified

theorem only_a_paired_unrevoked_peer_is_answered (p r s i : Bool) (h : mayAnswer p r s i = true) :
    p = true ∧ r = false := by
  cases p <;> cases r <;> simp_all [mayAnswer]

theorem only_objects_of_a_shared_project (p r s i : Bool) (h : mayAnswer p r s i = true) : s = true ∧ i = true := by
  cases s <;> cases i <;> simp_all [mayAnswer]

theorem revoking_ends_access (p s i : Bool) : mayAnswer p true s i = false := by
  simp [mayAnswer]

theorem never_every_interface (p l : Bool) : mayListen p l true = false := by
  simp [mayListen]

theorem never_a_public_address : mayListen false false false = false := by decide

example : mayAnswer true false true true = true := by decide

end AetherVaultFormal.DriverPeer
