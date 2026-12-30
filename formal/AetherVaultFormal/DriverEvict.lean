import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.eviction`: dropping cache entries

Entries come in the order the policy would drop them, each with its size and whether it is protected (pinned, open, held for
a job). Walking the order, protected entries are skipped and others dropped until the total fits the target. Nothing
protected is ever dropped, nothing is dropped while the cache fits, and when the walk ends over budget, every unprotected
entry is gone.

The order has two segments. Entries read again may hold a share of the budget (`stay`): the most recently used stay while
they fit, the rest go back among the entries read once. `before` is the order itself.
-/

namespace AetherVaultFormal.DriverEvict

abbrev Entry := Nat × Nat × Bool

def go (target : Nat) : Nat → List Entry → List Entry
  | _, [] => []
  | total, e :: es =>
    if total ≤ target then []
    else if e.2.2 then go target total es
    else e :: go target (total - e.2.1) es

theorem none_protected (target : Nat) : ∀ (es : List Entry) total, ∀ e ∈ go target total es, e.2.2 = false := by
  intro es
  induction es with
  | nil => intro total e he; simp [go] at he
  | cons x es ih =>
    intro total e he
    unfold go at he
    split at he
    · simp at he
    · split at he
      · exact ih _ e he
      · rename_i hp
        rcases List.mem_cons.mp he with h | h
        · subst h; simpa using hp
        · exact ih _ e h

theorem subset (target : Nat) : ∀ (es : List Entry) total, ∀ e ∈ go target total es, e ∈ es := by
  intro es
  induction es with
  | nil => intro total e he; simp [go] at he
  | cons x es ih =>
    intro total e he
    unfold go at he
    split at he
    · simp at he
    · split at he
      · exact List.mem_cons_of_mem _ (ih _ e he)
      · rcases List.mem_cons.mp he with h | h
        · exact List.mem_cons.mpr (Or.inl h)
        · exact List.mem_cons_of_mem _ (ih _ e h)

theorem fits_means_nothing_dropped (target total : Nat) (es : List Entry) (h : total ≤ target) : go target total es = [] := by
  cases es with
  | nil => rfl
  | cons x es => simp [go, h]

/-- The walk ends within budget, or every unprotected entry was dropped. -/
theorem within_budget_or_exhausted (target : Nat) : ∀ (es : List Entry) total,
    total - ((go target total es).map (fun e => e.2.1)).sum ≤ target ∨ ∀ e ∈ es, e.2.2 = false → e ∈ go target total es := by
  intro es
  induction es with
  | nil => intro total; right; simp
  | cons x es ih =>
    intro total
    unfold go
    split
    · left; simpa using ‹total ≤ target›
    · split
      · rename_i hp
        rcases ih total with h | h
        · left; exact h
        · right
          intro e he hf
          rcases List.mem_cons.mp he with h' | h'
          · subst h'; simp_all
          · exact h e h' hf
      · rename_i hp
        rcases ih (total - x.2.1) with h | h
        · left
          simp only [List.map_cons, List.sum_cons]
          rw [← Nat.sub_sub]
          exact h
        · right
          intro e he hf
          rcases List.mem_cons.mp he with h' | h'
          · exact List.mem_cons.mpr (Or.inl h')
          · exact List.mem_cons_of_mem _ (h e h' hf)

/-- How many of the entries read again, given last used first, stay within `cap`. -/
def stay (cap : Nat) : Nat → List Nat → Nat
  | _, [] => 0
  | total, s :: ss => if total + s > cap then 0 else 1 + stay cap (total + s) ss

theorem stay_fits (cap : Nat) : ∀ (ss : List Nat) total, total ≤ cap → total + (ss.take (stay cap total ss)).sum ≤ cap := by
  intro ss
  induction ss with
  | nil => intro total h; simpa [stay] using h
  | cons s ss ih =>
    intro total h
    unfold stay
    split
    · simpa using h
    · have := ih (total + s) (by omega)
      rw [Nat.add_comm 1]
      simp only [List.take_succ_cons, List.sum_cons]
      omega

/-- Nobody is sent back who would still have fitted. -/
theorem stay_longest (cap : Nat) : ∀ (ss : List Nat) total, stay cap total ss < ss.length →
    cap < total + (ss.take (stay cap total ss + 1)).sum := by
  intro ss
  induction ss with
  | nil => intro total h; simp [stay] at h
  | cons s ss ih =>
    intro total h
    unfold stay at h ⊢
    split
    · simp only [List.take_succ_cons, List.take_zero, List.sum_cons, List.sum_nil]
      omega
    · rename_i hfit
      rw [ite_eq_right hfit, List.length_cons] at h
      have := ih (total + s) (by omega)
      rw [Nat.add_comm 1]
      simp only [List.take_succ_cons, List.sum_cons]
      omega

structure Key where
  priority : Nat
  expected : Bool
  again : Bool
  used : Nat
deriving Inhabited

/-- `a` is dropped before `b`. -/
def before (a b : Key) : Bool :=
  if a.priority ≠ b.priority then decide (a.priority < b.priority)
  else if a.expected ≠ b.expected then b.expected
  else if a.again ≠ b.again then b.again
  else decide (a.used < b.used)

theorem expected_goes_later (a b : Key) (h : a.priority = b.priority) (ha : a.expected = false) (hb : b.expected = true) :
    before a b = true := by simp [before, h, ha, hb]

theorem once_before_again (a b : Key) (h : a.priority = b.priority) (he : a.expected = b.expected) (ha : a.again = false)
    (hb : b.again = true) : before a b = true := by simp [before, h, he, ha, hb]

theorem never_both_first (a b : Key) (h : before a b = true) : before b a = false := by
  unfold before at h ⊢
  by_cases hp : a.priority = b.priority
  · by_cases he : a.expected = b.expected
    · by_cases hg : a.again = b.again
      · simp [hp, he, hg] at h ⊢; omega
      · have hg' : b.again ≠ a.again := Ne.symm hg
        simp [hp, he, hg, hg'] at h ⊢; cases hb : b.again <;> cases ha : a.again <;> simp_all
    · have he' : b.expected ≠ a.expected := Ne.symm he
      simp [hp, he, he'] at h ⊢; cases hb : b.expected <;> cases ha : a.expected <;> simp_all
  · have hp' : b.priority ≠ a.priority := Ne.symm hp
    simp [hp, hp'] at h ⊢; omega

example : (go 10 30 [(0, 12, false), (1, 8, true), (2, 10, false), (3, 5, false)]).map (·.1) = [0, 2] := by decide
example : (go 100 30 [(0, 12, false)]).map (·.1) = [] := by decide

end AetherVaultFormal.DriverEvict
