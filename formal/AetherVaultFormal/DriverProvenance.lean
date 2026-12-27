/-!
# `av_driver.rules.provenance`: what is called verified

An observation names a place in the file, a digest and whether the whole piece was checked. Only a matching whole
observation makes a piece "verified".
-/

namespace AetherVaultFormal.DriverProvenance

structure Seen where
  place : Nat
  digest : Nat
  whole : Bool

inductive State
  | verified | partly | unread
  deriving DecidableEq, Repr

def hit (i d : Nat) (s : Seen) : Bool := s.place == i && s.digest == d

def state (i d : Nat) (seen : List Seen) : State :=
  if seen.any (fun s => hit i d s && s.whole) then .verified
  else if seen.any (hit i d) then .partly else .unread

def allVerified (pieces : List Nat) (seen : List Seen) : Bool :=
  (List.range pieces.length).all (fun i => state i (pieces.getD i 0) seen == .verified)

theorem verified_means_seen_whole (i d : Nat) (seen : List Seen) (h : state i d seen = .verified) :
    ∃ s ∈ seen, s.place = i ∧ s.digest = d ∧ s.whole = true := by
  unfold state at h
  split at h
  · rename_i hv
    rcases List.any_eq_true.mp hv with ⟨s, hs, hp⟩
    simp [hit] at hp
    exact ⟨s, hs, hp.1.1, hp.1.2, hp.2⟩
  · split at h <;> cases h

theorem nothing_seen_nothing_claimed (i d : Nat) : state i d [] = .unread := rfl

theorem another_piece_proves_nothing (i d : Nat) (seen : List Seen) (h : ∀ s ∈ seen, s.place ≠ i ∨ s.digest ≠ d) :
    state i d seen = .unread := by
  have hmiss : ∀ s ∈ seen, hit i d s = false := by
    intro s hs
    rcases h s hs with hp | hd
    · simp [hit, hp]
    · simp [hit, hd]
  have h1 : seen.any (fun s => hit i d s && s.whole) = false := by
    rw [List.any_eq_false]; intro s hs; simp [hmiss s hs]
  have h2 : seen.any (hit i d) = false := by
    rw [List.any_eq_false]; intro s hs; simp [hmiss s hs]
  simp [state, h1, h2]

theorem all_verified_means_every_piece (pieces : List Nat) (seen : List Seen) (h : allVerified pieces seen = true)
    (i : Nat) (hi : i < pieces.length) : state i (pieces.getD i 0) seen = .verified := by
  have := List.all_eq_true.mp h i (List.mem_range.mpr hi)
  simpa using this

example : state 0 7 [⟨0, 7, true⟩] = .verified ∧ state 0 7 [⟨0, 7, false⟩] = .partly := by decide

end AetherVaultFormal.DriverProvenance
