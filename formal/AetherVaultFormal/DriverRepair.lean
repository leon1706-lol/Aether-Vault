/-!
# `av_driver.rules.repair`: self-repair

An object is replaced only by bytes with the right hash, what was there before is set aside (never deleted), sound objects
are left alone, and the background pass runs at most once a week, on mains power, while the PC is idle.
-/

namespace AetherVaultFormal.DriverRepair

def due (now last : Nat) (enabled mains busy : Bool) : Bool := enabled && mains && !busy && decide (604800 ≤ now - last)

/-- The index of the first copy with the right hash. -/
def firstSound : List Bool → Option Nat
  | [] => none
  | true :: _ => some 0
  | false :: r => (firstSound r).map (· + 1)

inductive Verdict | keep | repaired | lost
deriving Repr, DecidableEq

def verdict (currentSound : Bool) (found : Option Nat) : Verdict :=
  if currentSound then .keep else if found.isSome then .repaired else .lost

/-- One object's place in the store and in quarantine; content and hash are numbers, a copy is sound when they agree. -/
structure Slot where
  here : Option Nat
  quarantine : List Nat := []

def repair (digest : Nat) (s : Slot) (candidates : List Nat) : Slot :=
  match s.here with
  | some c =>
    if c = digest then s
    else ⟨candidates.find? (· == digest), c :: s.quarantine⟩
  | none => ⟨candidates.find? (· == digest), s.quarantine⟩

theorem a_new_copy_has_the_right_hash (digest : Nat) (s : Slot) (candidates : List Nat) (c : Nat)
    (h : (repair digest s candidates).here = some c) : c = digest := by
  unfold repair at h
  split at h
  · rename_i old hold
    split at h
    · rename_i eq
      rw [hold] at h
      cases h
      exact eq
    · have := List.find?_some h
      simpa using this
  · have := List.find?_some h
    simpa using this

theorem a_sound_object_is_untouched (digest : Nat) (s : Slot) (candidates : List Nat) (h : s.here = some digest) :
    repair digest s candidates = s := by
  simp [repair, h]

theorem nothing_is_ever_lost (digest : Nat) (s : Slot) (candidates : List Nat) (c : Nat) (h : s.here = some c) :
    (repair digest s candidates).here = some c ∨ c ∈ (repair digest s candidates).quarantine := by
  unfold repair
  rw [h]
  dsimp only
  split
  · exact Or.inl h
  · exact Or.inr List.mem_cons_self

theorem only_on_an_idle_pc_on_mains (now last : Nat) (enabled mains busy : Bool) (h : due now last enabled mains busy = true) :
    enabled = true ∧ mains = true ∧ busy = false ∧ 604800 ≤ now - last := by
  simp [due] at h
  exact ⟨h.1.1.1, h.1.1.2, h.1.2, h.2⟩

theorem the_first_sound_copy_is_used : ∀ (l : List Bool) (i : Nat), firstSound l = some i → l[i]? = some true
  | [], _, h => by simp [firstSound] at h
  | true :: _, i, h => by
    simp [firstSound] at h
    subst h
    rfl
  | false :: r, i, h => by
    simp [firstSound] at h
    obtain ⟨j, hj, rfl⟩ := h
    simpa using the_first_sound_copy_is_used r j hj

-- a damaged object with a sound candidate is repaired
example : (repair 5 ⟨some 4, []⟩ [3, 5]).here = some 5 := by decide

end AetherVaultFormal.DriverRepair
