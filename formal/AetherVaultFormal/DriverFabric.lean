/-!
# `av_driver.rules.fabric`: home nodes, gone members and grants
-/

namespace AetherVaultFormal.DriverFabric

/-- `a` comes before `b`: the higher score, then the smaller name. -/
def before (a b : String × Nat) : Bool := decide (a.2 > b.2) || (a.2 == b.2 && decide (a.1 < b.1))

/-- A member is home to the object when fewer than `copies` members come before it. -/
def isOwner (members : List (String × Nat)) (copies : Nat) (n : String × Nat) : Bool :=
  decide (n ∈ members) && decide ((members.filter (fun m => before m n)).length < copies)

/-- The order in which the members were learned does not matter: every node names the same homes. -/
theorem same_members_same_owners {a b : List (String × Nat)} (h : a.Perm b) (k : Nat) (n : String × Nat) :
    isOwner a k n = isOwner b k n := by
  have hl := (h.filter (fun m => before m n)).length_eq
  have hm : n ∈ a ↔ n ∈ b := h.mem_iff
  simp [isOwner, hl, hm]

/-- A joining node takes over only for itself: nobody else becomes a home because of it. -/
theorem a_join_makes_no_other_owner (x : String × Nat) (ms : List (String × Nat)) (k : Nat) (n : String × Nat)
    (hne : n ≠ x) (h : isOwner (x :: ms) k n = true) : isOwner ms k n = true := by
  simp only [isOwner, Bool.and_eq_true, decide_eq_true_eq, List.mem_cons] at h ⊢
  refine ⟨h.1.resolve_left hne, ?_⟩
  refine Nat.lt_of_le_of_lt ?_ h.2
  rw [List.filter_cons]
  split <;> simp

/-- A leaving node takes away only its own share: every other home stays one. -/
theorem a_leave_keeps_other_owners (x : String × Nat) (ms : List (String × Nat)) (k : Nat) (n : String × Nat)
    (hn : n ∈ ms) (h : isOwner (x :: ms) k n = true) : isOwner ms k n = true := by
  simp only [isOwner, Bool.and_eq_true, decide_eq_true_eq] at h ⊢
  refine ⟨hn, ?_⟩
  refine Nat.lt_of_le_of_lt ?_ h.2
  rw [List.filter_cons]
  split <;> simp

def memberState (silent : Nat) : String :=
  if silent < 15 then "alive" else if silent < 60 then "suspect" else "gone"

theorem only_long_silence_removes (s : Nat) (h : s < 60) : memberState s ≠ "gone" := by
  unfold memberState
  split
  · decide
  · simp [h]

def mayServe (signed : Bool) (now issued expires : Nat) (sameProject inCommit : Bool) : Bool :=
  signed && (decide (issued ≤ now) && decide (now < expires) && decide (expires ≤ issued + 900)) && sameProject && inCommit

theorem serving_needs_a_current_signed_grant (s p c : Bool) (now i e : Nat) (h : mayServe s now i e p c = true) :
    s = true ∧ now < e ∧ e ≤ i + 900 ∧ p = true ∧ c = true := by
  simp only [mayServe, Bool.and_eq_true, decide_eq_true_eq] at h
  exact ⟨h.1.1.1, h.1.1.2.1.2, h.1.1.2.2, h.1.2, h.2⟩

theorem an_expired_grant_never_serves (s p c : Bool) (now i e : Nat) (h : e ≤ now) : mayServe s now i e p c = false := by
  simp [mayServe, Nat.not_lt.mpr h]

example : mayServe true 10 5 20 true true = true := by decide

end AetherVaultFormal.DriverFabric
