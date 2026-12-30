/-!
# `av_integrations.rules.order.order`: what is needed comes first, every project once
-/

namespace AetherVaultFormal.MigrationOrder

/-- Everything `p` needs from the projects being moved is already placed. -/
def ready (needs : Nat → List Nat) (all placed : List Nat) (p : Nat) : Bool :=
  (needs p).all (fun n => decide (n ∈ placed) || !decide (n ∈ all))

def next (needs : Nat → List Nat) (all placed : List Nat) : Option Nat :=
  all.find? (fun p => !decide (p ∈ placed) && ready needs all placed p)

def go (needs : Nat → List Nat) (all : List Nat) : Nat → List Nat → List Nat
  | 0, placed => placed
  | fuel + 1, placed =>
    match next needs all placed with
    | none => placed
    | some p => go needs all fuel (placed ++ [p])

def placed (needs : Nat → List Nat) (all : List Nat) : List Nat := go needs all all.length []

def stuck (needs : Nat → List Nat) (all : List Nat) : List Nat :=
  all.filter (fun p => !decide (p ∈ placed needs all))

def order (needs : Nat → List Nat) (all : List Nat) : List Nat := placed needs all ++ stuck needs all

/-- Built one ready project at a time. -/
inductive Built (needs : Nat → List Nat) (all : List Nat) : List Nat → Prop
  | empty : Built needs all []
  | add {l p} : Built needs all l → p ∈ all → p ∉ l → ready needs all l p = true → Built needs all (l ++ [p])

theorem go_built (needs : Nat → List Nat) (all : List Nat) (fuel : Nat) (l : List Nat) (h : Built needs all l) :
    Built needs all (go needs all fuel l) := by
  induction fuel generalizing l with
  | zero => exact h
  | succ fuel ih =>
    unfold go
    split
    · exact h
    · rename_i p hp
      have hmem : p ∈ all := List.mem_of_find?_eq_some hp
      have hcond := List.find?_some hp
      simp only [Bool.and_eq_true, Bool.not_eq_true', decide_eq_false_iff_not] at hcond
      exact ih _ (Built.add h hmem hcond.1 hcond.2)

theorem placed_built (needs : Nat → List Nat) (all : List Nat) : Built needs all (placed needs all) :=
  go_built needs all _ [] Built.empty

/-- What a placed project needs stands before it. -/
theorem needed_first {needs : Nat → List Nat} {all l : List Nat} (h : Built needs all l) :
    ∀ pre p post, l = pre ++ p :: post → ∀ n ∈ needs p, n ∈ all → n ∈ pre := by
  induction h with
  | empty => intro pre p post e; simp at e
  | @add l q _ _ _ hready ih =>
    intro pre p post e n hn hall
    rcases List.eq_nil_or_concat post with rfl | ⟨front, last, rfl⟩
    · have := List.append_inj' e (by simp)
      obtain ⟨rfl, hq⟩ := this
      cases hq
      have := (List.all_eq_true.mp hready) n hn
      simpa [hall] using this
    · have e' : l ++ [q] = (pre ++ p :: front) ++ [last] := by simpa using e
      exact ih pre p front (List.append_inj' e' (by simp)).1 n hn hall

theorem built_nodup {needs : Nat → List Nat} {all l : List Nat} (h : Built needs all l) : l.Nodup := by
  induction h with
  | empty => exact List.nodup_nil
  | add _ _ hnew _ ih =>
    rw [List.nodup_append]
    refine ⟨ih, by simp, ?_⟩
    intro a ha b hb
    simp at hb
    subst hb
    exact fun e => hnew (e ▸ ha)

theorem built_subset {needs : Nat → List Nat} {all l : List Nat} (h : Built needs all l) : ∀ p ∈ l, p ∈ all := by
  induction h with
  | empty => simp
  | add _ hmem _ _ ih =>
    intro x hx
    rcases List.mem_append.mp hx with h | h
    · exact ih x h
    · simp at h; exact h ▸ hmem

/-- Nothing is left out and nothing is added. -/
theorem same_projects (needs : Nat → List Nat) (all : List Nat) (p : Nat) : p ∈ order needs all ↔ p ∈ all := by
  unfold order stuck
  constructor
  · intro h
    rcases List.mem_append.mp h with h | h
    · exact built_subset (placed_built needs all) p h
    · exact (List.mem_filter.mp h).1
  · intro h
    by_cases hp : p ∈ placed needs all
    · exact List.mem_append_left _ hp
    · exact List.mem_append_right _ (List.mem_filter.mpr ⟨h, by simp [hp]⟩)

/-- No project is moved twice. -/
theorem once (needs : Nat → List Nat) (all : List Nat) (h : all.Nodup) : (order needs all).Nodup := by
  unfold order stuck
  rw [List.nodup_append]
  refine ⟨built_nodup (placed_built needs all), h.filter _, ?_⟩
  intro a ha b hb e
  have := (List.mem_filter.mp hb).2
  simp only [Bool.not_eq_true', decide_eq_false_iff_not] at this
  exact this (e ▸ ha)

end AetherVaultFormal.MigrationOrder
