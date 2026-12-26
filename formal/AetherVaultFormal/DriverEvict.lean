import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.eviction`: dropping cache entries

Entries come in the order the policy would drop them, each with its size and whether it is protected (pinned, open, held for
a job). Walking the order, protected entries are skipped and others dropped until the total fits the target. Nothing
protected is ever dropped, nothing is dropped while the cache fits, and when the walk ends over budget, every unprotected
entry is gone.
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

example : (go 10 30 [(0, 12, false), (1, 8, true), (2, 10, false), (3, 5, false)]).map (·.1) = [0, 2] := by decide
example : (go 100 30 [(0, 12, false)]).map (·.1) = [] := by decide

end AetherVaultFormal.DriverEvict
