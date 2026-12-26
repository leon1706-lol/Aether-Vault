/-!
# `av_driver.rules.guarantee`: what a mount promises

Offline never starts a transfer, `complete` is ready only when every selected piece is held, no mode lowers verification
below what it promises, and a file is reported as missing exactly when one of its pieces is absent.
-/

namespace AetherVaultFormal.DriverGuarantee

inductive Mode
  | onDemand | strict | offline | complete
  deriving DecidableEq, Repr

inductive Level
  | stamp | session | always
  deriving DecidableEq, Repr

def rank : Level → Nat
  | .stamp => 0 | .session => 1 | .always => 2

def mayFetch : Mode → Bool
  | .offline => false
  | _ => true

def acceptsCommit (m : Mode) (verified allowed : Bool) : Bool := verified || (allowed && m != .strict && m != .complete)

def verifyLevel (m : Mode) (configured : Level) : Level :=
  if m = .strict then .always else if m = .complete ∧ configured = .stamp then .session else configured

def ready (m : Mode) (selected held : List Nat) : Bool := m != .complete || selected.all held.contains

def missing (files : List (Nat × List Nat)) (present : List Nat) : List Nat :=
  (files.filter (fun f => f.2.any (fun p => !present.contains p))).map (·.1)

theorem offline_never_fetches : mayFetch .offline = false := rfl

theorem only_offline_refuses (m : Mode) (h : mayFetch m = false) : m = .offline := by cases m <;> simp_all [mayFetch]

theorem complete_means_all_held (selected held : List Nat) (h : ready .complete selected held = true) :
    ∀ p ∈ selected, p ∈ held := by
  intro p hp
  simp [ready, List.all_eq_true] at h
  exact h p hp

theorem strict_and_complete_need_a_verified_commit (m : Mode) (hm : m = .strict ∨ m = .complete) (verified allowed : Bool)
    (h : acceptsCommit m verified allowed = true) : verified = true := by
  rcases hm with rfl | rfl <;> simp [acceptsCommit] at h <;> exact h

theorem unverified_needs_a_request (m : Mode) (h : acceptsCommit m false false = true) : False := by
  simp [acceptsCommit] at h

theorem level_never_lowered (m : Mode) (c : Level) : rank c ≤ rank (verifyLevel m c) := by
  cases m <;> cases c <;> decide

theorem strict_checks_every_time (c : Level) : verifyLevel .strict c = .always := rfl

theorem complete_checks_at_least_once (c : Level) : 1 ≤ rank (verifyLevel .complete c) := by cases c <;> decide

theorem not_missing_means_all_present (files : List (Nat × List Nat)) (present : List Nat) (f : Nat × List Nat)
    (hf : f ∈ files) (hn : ∀ g ∈ files, g.1 = f.1 → g = f) (h : f.1 ∉ missing files present) : ∀ p ∈ f.2, p ∈ present := by
  intro p hp
  apply Classical.byContradiction
  intro hmiss
  apply h
  simp only [missing, List.mem_map, List.mem_filter]
  refine ⟨f, ⟨hf, ?_⟩, rfl⟩
  simp only [List.any_eq_true]
  exact ⟨p, hp, by simp [hmiss]⟩

example : ready .complete [1, 2] [2, 1] = true := by decide

end AetherVaultFormal.DriverGuarantee
