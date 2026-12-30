/-!
# `av_integrations.rules.sync`: no silent overwrite, no loop, conflicts stay visible, deletions stay
-/

namespace AetherVaultFormal.SyncDecision

inductive Policy | source | av | branch | ask
  deriving DecidableEq, Repr

inductive Decision | same | ours | theirs | conflict | isOpen
  deriving DecidableEq, Repr

structure State where
  base : Option Nat
  here : Option Nat
  there : Option Nat
  seen : Option (Option Nat)

structure Out where
  decision : Decision
  here : Option Nat
  there : Option Nat
  kept : Option (Option Nat)
  base : Option Nat
  seen : Option (Option Nat)

def judge (s : State) (follows : Bool) : Decision :=
  if s.here = s.there then .same
  else if s.there = s.base then .ours
  else if s.here = s.base ∧ follows = true then .theirs
  else if s.seen = some s.there then .isOpen
  else .conflict

def settle (s : State) (twoWay : Bool) (policy : Policy) : Decision → Out
  | .same => ⟨.same, s.here, s.there, none, s.here, none⟩
  | .theirs => ⟨.theirs, s.there, s.there, none, s.there, none⟩
  | .ours =>
    if twoWay then ⟨.ours, s.here, s.here, none, s.here, none⟩ else ⟨.ours, s.here, s.there, none, s.base, s.seen⟩
  | .isOpen => ⟨.isOpen, s.here, s.there, none, s.base, s.seen⟩
  | .conflict =>
    match policy with
    | .source => ⟨.conflict, s.there, s.there, some s.here, s.there, none⟩
    | .av =>
      if twoWay then ⟨.conflict, s.here, s.here, some s.there, s.here, none⟩
      else ⟨.conflict, s.here, s.there, none, s.base, some s.there⟩
    | .branch => ⟨.conflict, s.here, s.there, some s.there, s.base, some s.there⟩
    | .ask => ⟨.conflict, s.here, s.there, none, s.base, s.seen⟩

def step (s : State) (follows twoWay : Bool) (policy : Policy) : Out := settle s twoWay policy (judge s follows)

def next (o : Out) : State := ⟨o.base, o.here, o.there, o.seen⟩

/-- What is here is only replaced when it had not changed, or when it is kept beside. -/
theorem here_never_lost (s : State) (f t : Bool) (p : Policy) (h : (step s f t p).here ≠ s.here) :
    s.here = s.base ∨ (step s f t p).kept = some s.here := by
  unfold step judge at *
  split at h
  · exact absurd rfl h
  · split at h
    · cases t <;> exact absurd rfl h
    · split at h
      · rename_i hb
        exact Or.inl hb.1
      · split at h
        · exact absurd rfl h
        · rename_i h1 h2 h3 h4
          cases p <;> cases t <;> first
            | exact absurd rfl h
            | (right; simp [settle, h1, h2, h3, h4])

theorem there_never_lost (s : State) (f t : Bool) (p : Policy) (h : (step s f t p).there ≠ s.there) :
    t = true ∧ (s.there = s.base ∨ (step s f t p).kept = some s.there) := by
  unfold step judge at *
  split at h
  · exact absurd rfl h
  · split at h
    · rename_i hb
      cases t
      · exact absurd rfl h
      · exact ⟨rfl, Or.inl hb⟩
    · split at h
      · exact absurd rfl h
      · split at h
        · exact absurd rfl h
        · rename_i h1 h2 h3 h4
          cases p <;> cases t <;> first
            | exact absurd rfl h
            | exact ⟨rfl, Or.inr (by simp [settle, h1, h2, h3, h4])⟩

/-- A deletion here is not undone while the source holds what it held before. -/
theorem deleted_stays (s : State) (f t : Bool) (p : Policy) (hd : s.here = none) (hb : s.there = s.base) :
    (step s f t p).here = none := by
  by_cases h : s.here = s.there
  · have judged : judge s f = .same := by simp [judge, h]
    simpa [step, judged, settle] using hd
  · have judged : judge s f = .ours := by simp only [judge, if_neg h, if_pos hb]
    cases t <;> simpa [step, judged, settle] using hd

theorem both_changed_is_visible (s : State) (f t : Bool) (p : Policy) (h1 : s.here ≠ s.there) (h2 : s.there ≠ s.base)
    (h3 : s.here ≠ s.base) : (step s f t p).decision = .conflict ∨ (step s f t p).decision = .isOpen := by
  unfold step judge
  rw [if_neg h1, if_neg h2, if_neg (fun h => h3 h.1)]
  split
  · exact Or.inr rfl
  · cases p <;> cases t <;> simp [settle]

/-- A second round with nothing new changes neither side and keeps nothing again. -/
theorem no_loop (s : State) (f t : Bool) (p : Policy) :
    (step (next (step s f t p)) f t p).here = (step s f t p).here ∧
    (step (next (step s f t p)) f t p).there = (step s f t p).there ∧
    (step (next (step s f t p)) f t p).kept = none := by
  -- once both sides hold the same, the next round finds them equal
  have equal : ∀ v b m, (step ⟨b, v, v, m⟩ f t p).here = v ∧ (step ⟨b, v, v, m⟩ f t p).there = v ∧
      (step ⟨b, v, v, m⟩ f t p).kept = none := by
    intro v b m
    simp [step, judge, settle]
  -- and a round that left everything as it was is simply repeated
  have again : next (step s f t p) = s → (step s f t p).kept = none →
      (step (next (step s f t p)) f t p).here = (step s f t p).here ∧
      (step (next (step s f t p)) f t p).there = (step s f t p).there ∧
      (step (next (step s f t p)) f t p).kept = none := by
    intro hs hk
    rw [hs]
    exact ⟨rfl, rfl, hk⟩
  by_cases h1 : s.here = s.there
  · have : step s f t p = ⟨.same, s.here, s.there, none, s.here, none⟩ := by simp [step, judge, h1, settle]
    rw [this]
    simpa [next, ← h1] using equal s.here s.here none
  · by_cases h2 : s.there = s.base
    · have judged : judge s f = .ours := by simp only [judge, if_neg h1, if_pos h2]
      cases t with
      | true =>
        have : step s f true p = ⟨.ours, s.here, s.here, none, s.here, none⟩ := by simp [step, judged, settle]
        rw [this]
        simpa [next] using equal s.here s.here none
      | false =>
        have : step s f false p = ⟨.ours, s.here, s.there, none, s.base, s.seen⟩ := by simp [step, judged, settle]
        exact again (by rw [this]; rfl) (by rw [this])
    · by_cases h3 : s.here = s.base ∧ f = true
      · have judged : judge s f = .theirs := by simp only [judge, if_neg h1, if_neg h2, if_pos h3]
        have : step s f t p = ⟨.theirs, s.there, s.there, none, s.there, none⟩ := by simp [step, judged, settle]
        rw [this]
        simpa [next] using equal s.there s.there none
      · by_cases h4 : s.seen = some s.there
        · have judged : judge s f = .isOpen := by simp only [judge, if_neg h1, if_neg h2, if_neg h3, if_pos h4]
          have : step s f t p = ⟨.isOpen, s.here, s.there, none, s.base, s.seen⟩ := by simp [step, judged, settle]
          exact again (by rw [this]; rfl) (by rw [this])
        · have judged : judge s f = .conflict := by simp only [judge, if_neg h1, if_neg h2, if_neg h3, if_neg h4]
          -- a conflict that was set aside is open in the next round
          have open_ : (step ⟨s.base, s.here, s.there, some s.there⟩ f t p).here = s.here ∧
              (step ⟨s.base, s.here, s.there, some s.there⟩ f t p).there = s.there ∧
              (step ⟨s.base, s.here, s.there, some s.there⟩ f t p).kept = none := by
            simp [step, judge, h1, h2, h3, settle]
          cases p with
          | source =>
            have : step s f t .source = ⟨.conflict, s.there, s.there, some s.here, s.there, none⟩ := by
              simp [step, judged, settle]
            rw [this]
            simpa [next] using equal s.there s.there none
          | av =>
            cases t with
            | true =>
              have : step s f true .av = ⟨.conflict, s.here, s.here, some s.there, s.here, none⟩ := by
                simp [step, judged, settle]
              rw [this]
              simpa [next] using equal s.here s.here none
            | false =>
              have : step s f false .av = ⟨.conflict, s.here, s.there, none, s.base, some s.there⟩ := by
                simp [step, judged, settle]
              rw [this]
              simpa [next] using open_
          | branch =>
            have : step s f t .branch = ⟨.conflict, s.here, s.there, some s.there, s.base, some s.there⟩ := by
              simp [step, judged, settle]
            rw [this]
            simpa [next] using open_
          | ask =>
            have : step s f t .ask = ⟨.conflict, s.here, s.there, none, s.base, s.seen⟩ := by
              simp [step, judged, settle]
            exact again (by rw [this]; rfl) (by rw [this])

end AetherVaultFormal.SyncDecision
