/-!
# `av_driver.rules.agents`: what an agent may do

Modes are ranked (read 0, overlay 1, commit 2). A rule allows or denies, with or without a mode.
-/

namespace AetherVaultFormal.DriverAgent

structure Rule where
  allow : Bool
  mode : Option Nat

def denies (wanted : Nat) (r : Rule) : Bool := !r.allow && (match r.mode with | none => true | some m => decide (m ≤ wanted))

def grants (wanted : Nat) (r : Rule) : Bool := r.allow && (match r.mode with | none => true | some m => decide (wanted ≤ m))

def decideMode (known frozen : Bool) (wanted : Nat) (rules : List Rule) : Bool :=
  if !known || (frozen && decide (0 < wanted)) then false
  else if rules.any (denies wanted) then false else rules.any (grants wanted)

theorem unknown_gets_nothing (frozen : Bool) (wanted : Nat) (rules : List Rule) :
    decideMode false frozen wanted rules = false := by simp [decideMode]

theorem frozen_is_never_written (known : Bool) (wanted : Nat) (rules : List Rule) (h : 0 < wanted) :
    decideMode known true wanted rules = false := by simp [decideMode, h]

theorem allowed_only_by_a_rule (known frozen : Bool) (wanted : Nat) (rules : List Rule)
    (h : decideMode known frozen wanted rules = true) : ∃ r ∈ rules, grants wanted r = true := by
  unfold decideMode at h
  split at h
  · cases h
  · split at h
    · cases h
    · exact List.any_eq_true.mp h

theorem a_deny_wins (known frozen : Bool) (wanted : Nat) (rules : List Rule) (r : Rule) (hr : r ∈ rules)
    (hd : denies wanted r = true) : decideMode known frozen wanted rules = false := by
  unfold decideMode
  split
  · rfl
  · rw [if_pos (List.any_eq_true.mpr ⟨r, hr, hd⟩)]

theorem no_rules_means_no (known frozen : Bool) (wanted : Nat) : decideMode known frozen wanted [] = false := by
  unfold decideMode
  split <;> simp

theorem what_is_allowed_stays_allowed_for_reading (known : Bool) (wanted : Nat) (rules : List Rule)
    (h : decideMode known false wanted rules = true) : decideMode known false 0 rules = true := by
  unfold decideMode at h ⊢
  split at h
  · cases h
  · rename_i hk
    split at h
    · cases h
    · rename_i hd
      have hk' : (!known || (false && decide (0 < 0))) = false := by simpa using hk
      rw [hk']
      simp only [Bool.false_eq_true, if_false]
      have hnd : rules.any (denies 0) = false := by
        rw [List.any_eq_false]
        intro r hr hc
        apply hd
        refine List.any_eq_true.mpr ⟨r, hr, ?_⟩
        unfold denies at hc ⊢
        cases hm : r.mode with
        | none => simpa [hm] using hc
        | some m => simp [hm] at hc ⊢; exact ⟨hc.1, by omega⟩
      rw [hnd]
      simp only [Bool.false_eq_true, if_false]
      rcases List.any_eq_true.mp h with ⟨r, hr, hg⟩
      refine List.any_eq_true.mpr ⟨r, hr, ?_⟩
      unfold grants at hg ⊢
      cases hm : r.mode with
      | none => simpa [hm] using hg
      | some m => simp [hm] at hg ⊢; exact hg.1

example : decideMode true false 1 [⟨true, some 1⟩] = true ∧ decideMode true false 2 [⟨true, some 1⟩] = false := by decide

end AetherVaultFormal.DriverAgent
