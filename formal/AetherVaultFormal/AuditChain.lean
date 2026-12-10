import Mathlib.Data.List.Basic

/-!
# `audit_chain.compute_chain_hash` and `audit_chain_verify.verify_export`

A row carries a payload and a chain hash `H(prev, payload)`. `H` is abstract; the tamper theorems assume it is
collision free (`hinj`) and never returns its own `prev` (`hfresh`), as sha256 does for all practical purposes.
-/

namespace AetherVaultFormal.AuditChain

variable {P Hash : Type} [DecidableEq Hash] [DecidableEq P]

structure Row (P Hash : Type) where
  payload : P
  hash : Hash

variable (H : Option Hash → P → Hash)

/-- `verify_export`'s walk: every row's hash must equal `H prev payload`, where `prev` is the previous row's hash. -/
def verifyFrom : Option Hash → List (Row P Hash) → Bool
  | _, [] => true
  | prev, r :: rs => decide (r.hash = H prev r.payload) && verifyFrom (some r.hash) rs

/-- The index of the first row that does not check (the `broken_at` of the verifier), or `none` when the chain is intact. -/
def brokenAt : Option Hash → List (Row P Hash) → Nat → Option Nat
  | _, [], _ => none
  | prev, r :: rs, i => if r.hash = H prev r.payload then brokenAt (some r.hash) rs (i + 1) else some i

theorem verify_nil (prev : Option Hash) : verifyFrom H prev ([] : List (Row P Hash)) = true := rfl

theorem verify_cons (prev : Option Hash) (r : Row P Hash) (rs : List (Row P Hash)) :
    verifyFrom H prev (r :: rs) = true ↔ r.hash = H prev r.payload ∧ verifyFrom H (some r.hash) rs = true := by
  simp [verifyFrom]

theorem verify_ok_iff_no_break (prev : Option Hash) (rs : List (Row P Hash)) (i : Nat) :
    verifyFrom H prev rs = true ↔ brokenAt H prev rs i = none := by
  induction rs generalizing prev i with
  | nil => simp [verifyFrom, brokenAt]
  | cons r rs ih =>
    by_cases h : r.hash = H prev r.payload
    · have e1 : verifyFrom H prev (r :: rs) = verifyFrom H (some r.hash) rs := by simp [verifyFrom, h]
      have e2 : brokenAt H prev (r :: rs) i = brokenAt H (some r.hash) rs (i + 1) := by simp only [brokenAt, h, if_true]
      rw [e1, e2]; exact ih _ _
    · simp [verifyFrom, brokenAt, h]

/-- Editing any row's payload breaks the chain at that row. -/
theorem payload_tamper_detected (hinj : ∀ a b c d, H a b = H c d → a = c ∧ b = d) (prev : Option Hash) (r : Row P Hash)
    (rs : List (Row P Hash)) (p' : P) (hne : p' ≠ r.payload) (h : verifyFrom H prev (r :: rs) = true) :
    verifyFrom H prev ({ r with payload := p' } :: rs) = false := by
  rw [verify_cons] at h
  simp only [verifyFrom, Bool.and_eq_false_iff, decide_eq_false_iff_not]
  left
  intro e
  have := (hinj _ _ _ _ (h.1.symm.trans e)).2
  exact hne this.symm

/-- Removing a row from the middle breaks the chain at the row after it. -/
theorem delete_detected (hinj : ∀ a b c d, H a b = H c d → a = c ∧ b = d) (hfresh : ∀ prev p, some (H prev p) ≠ prev)
    (prev : Option Hash) (a b c : Row P Hash) (rs : List (Row P Hash))
    (h : verifyFrom H prev (a :: b :: c :: rs) = true) : verifyFrom H prev (a :: c :: rs) = false := by
  simp only [verify_cons] at h
  obtain ⟨ha, hb, hc, _⟩ := h
  simp only [verifyFrom, Bool.and_eq_false_iff, decide_eq_false_iff_not, Bool.and_eq_true, decide_eq_true_eq]
  right; left
  intro e
  have := (hinj _ _ _ _ (hc.symm.trans e)).1
  have h1 : a.hash = b.hash := (by simpa using this : b.hash = a.hash).symm
  exact hfresh (some a.hash) b.payload (by rw [← hb, h1])

/-- Swapping two adjacent rows breaks the chain. -/
theorem reorder_detected (hinj : ∀ a b c d, H a b = H c d → a = c ∧ b = d) (hfresh : ∀ prev p, some (H prev p) ≠ prev)
    (prev : Option Hash) (a b : Row P Hash) (rs : List (Row P Hash))
    (h : verifyFrom H prev (a :: b :: rs) = true) : verifyFrom H prev (b :: a :: rs) = false := by
  simp only [verify_cons] at h
  obtain ⟨ha, hb, _⟩ := h
  simp only [verifyFrom, Bool.and_eq_false_iff, decide_eq_false_iff_not]
  left
  intro e
  have := (hinj _ _ _ _ (hb.symm.trans e)).1
  exact hfresh prev a.payload (by rw [← ha]; exact this)

/-- Finding: dropping the tail of a valid chain leaves a valid chain, so an export alone cannot reveal truncation;
compare its last row against a head hash recorded elsewhere (`av audit verify --export --expect-last-hash`). -/
theorem truncation_undetected (prev : Option Hash) (rs : List (Row P Hash)) (n : Nat) (h : verifyFrom H prev rs = true) :
    verifyFrom H prev (rs.take n) = true := by
  induction rs generalizing prev n with
  | nil => simp [verifyFrom]
  | cons r rs ih =>
    rw [verify_cons] at h
    cases n with
    | zero => simp [verifyFrom]
    | succ n =>
      simp only [List.take_succ_cons, verify_cons]
      exact ⟨h.1, ih _ _ h.2⟩

theorem empty_export_is_valid (prev : Option Hash) : verifyFrom H prev ([] : List (Row P Hash)) = true := rfl

end AetherVaultFormal.AuditChain
