/-! Legal hold: models `av_server.holds_rules`. No sequence of allowed operations removes a held project's data. -/

namespace AetherVaultFormal.LegalHold

/-- One project's data only when that project is not held; data naming no project only when nothing is held. -/
def mayRemove (held : List String) : Option String → Bool
  | none => held.isEmpty
  | some project => !held.contains project

def mayRelease (hasReason : Bool) (setter releaser : String) (twoPerson : Bool) : Bool :=
  hasReason && !(twoPerson && releaser == setter)

/-- Items are named by their project; `held` are the projects under hold. -/
structure State where
  held : List String
  items : List String

inductive Op where
  | hold (project : String)
  | release (project : String)
  | remove (project : String)

def step (s : State) : Op → State
  | .hold p => { s with held := p :: s.held }
  | .release p => { s with held := s.held.filter (· != p) }
  | .remove p => if mayRemove s.held (some p) then { s with items := s.items.filter (· != p) } else s

def run (s : State) : List Op → State
  | [] => s
  | op :: rest => run (step s op) rest

/-- While a project is held and nobody releases it, whatever else happens its data stays. -/
theorem held_data_stays (p : String) : ∀ (ops : List Op) (s : State),
    s.held.contains p = true → p ∈ s.items → Op.release p ∉ ops → p ∈ (run s ops).items := by
  intro ops
  induction ops with
  | nil => intro s _ hi _; exact hi
  | cons op rest ih =>
    intro s hh hi hn
    have hrest : Op.release p ∉ rest := fun h => hn (List.mem_cons_of_mem _ h)
    refine ih (step s op) ?_ ?_ hrest
    · cases op with
      | hold q => simp [step] at hh ⊢; exact Or.inr hh
      | release q =>
        have hq : q ≠ p := fun h => hn (by simp [h])
        simp [step] at hh ⊢
        exact ⟨hh, fun h => hq h.symm⟩
      | remove q => simp only [step]; split <;> exact hh
    · cases op with
      | hold q => exact hi
      | release q => exact hi
      | remove q =>
        simp only [step]
        split
        · rename_i hm
          have hq : p ≠ q := by
            intro h
            subst h
            simp [mayRemove] at hm
            simp at hh
            exact hm hh
          exact List.mem_filter.mpr ⟨hi, by simp [hq]⟩
        · exact hi

/-- With two-person approval the one who set a hold cannot lift it. -/
theorem setter_cannot_release (who : String) (hasReason : Bool) : mayRelease hasReason who who true = false := by
  simp [mayRelease]

end AetherVaultFormal.LegalHold
