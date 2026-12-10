import Mathlib.Data.List.Basic

/-!
# `update_check._is_outdated`: version ordering

A version is a release tuple and an optional pre-release `(kind, n)` with kind `a` < `b` < `rc`; a final release
sorts after its pre-releases. Release tuples are zero-padded to a common length. `outdated current latest` is the
strict order, so it is irreflexive, asymmetric and transitive.
-/

namespace AetherVaultFormal.UpdateCheck

def lexLt : List Nat → List Nat → Bool
  | [], [] => false
  | [], _ :: _ => true
  | _ :: _, [] => false
  | a :: as, b :: bs => decide (a < b) || (a == b && lexLt as bs)

theorem lexLt_irrefl (l : List Nat) : lexLt l l = false := by
  induction l with
  | nil => rfl
  | cons a as ih => simp [lexLt, ih]

theorem lexLt_asymm (l m : List Nat) (h : lexLt l m = true) : lexLt m l = false := by
  induction l generalizing m with
  | nil => cases m <;> simp_all [lexLt]
  | cons a as ih =>
    cases m with
    | nil => simp [lexLt] at h
    | cons b bs =>
      simp only [lexLt, Bool.or_eq_true, decide_eq_true_eq, Bool.and_eq_true, beq_iff_eq] at h
      simp only [lexLt, Bool.or_eq_false_iff, decide_eq_false_iff_not, Bool.and_eq_false_iff, beq_eq_false_iff_ne, ne_eq]
      rcases h with h | ⟨rfl, h⟩
      · exact ⟨by omega, Or.inl (by omega)⟩
      · exact ⟨by omega, Or.inr (ih bs h)⟩

theorem lexLt_trans (l m n : List Nat) (h1 : lexLt l m = true) (h2 : lexLt m n = true) : lexLt l n = true := by
  induction l generalizing m n with
  | nil =>
    cases n with
    | nil => cases m <;> simp [lexLt] at h2
    | cons _ _ => simp [lexLt]
  | cons a as ih =>
    cases m with
    | nil => simp [lexLt] at h1
    | cons b bs =>
      cases n with
      | nil => simp [lexLt] at h2
      | cons c cs =>
        simp only [lexLt, Bool.or_eq_true, decide_eq_true_eq, Bool.and_eq_true, beq_iff_eq] at h1 h2 ⊢
        rcases h1 with h1 | ⟨rfl, h1⟩ <;> rcases h2 with h2 | ⟨rfl, h2⟩
        · exact Or.inl (by omega)
        · exact Or.inl (by omega)
        · exact Or.inl (by omega)
        · exact Or.inr ⟨rfl, ih bs cs h1 h2⟩

structure Version where
  release : List Nat
  pre : Option (Nat × Nat)

def padTo (n : Nat) (l : List Nat) : List Nat := l ++ List.replicate (n - l.length) 0

/-- Order key over a common release length: the padded release, then `(kind, n)`, with a final release as `(3, 0)`. -/
def key (n : Nat) (v : Version) : List Nat :=
  padTo n v.release ++ (match v.pre with | some (k, m) => [k, m] | none => [3, 0])

def outdated (current latest : Version) : Bool :=
  let n := max current.release.length latest.release.length
  lexLt (key n current) (key n latest)

theorem outdated_irreflexive (v : Version) : outdated v v = false := lexLt_irrefl _

theorem outdated_asymmetric (a b : Version) (h : outdated a b = true) : outdated b a = false := by
  unfold outdated at *
  rw [Nat.max_comm]
  exact lexLt_asymm _ _ h

/-- Transitive over versions whose releases have the same length (the padding makes any two comparable). -/
theorem outdated_transitive (a b c : Version) (hab : a.release.length = b.release.length)
    (hbc : b.release.length = c.release.length) (h1 : outdated a b = true) (h2 : outdated b c = true) :
    outdated a c = true := by
  unfold outdated at *
  have e1 : a.release.length = c.release.length := by omega
  simp only [← hab, ← hbc, Nat.max_self] at *
  exact lexLt_trans _ _ _ h1 h2

theorem prerelease_before_final (r : List Nat) (k m : Nat) (hk : k < 3) :
    outdated ⟨r, some (k, m)⟩ ⟨r, none⟩ = true := by
  unfold outdated key
  simp only [Nat.max_self]
  have : ∀ l : List Nat, lexLt (l ++ [k, m]) (l ++ [3, 0]) = true := by
    intro l
    induction l with
    | nil => simp [lexLt, hk]
    | cons a as ih => simp [lexLt, ih]
  exact this _

theorem newer_release_wins (a b : Nat) (h : a < b) (p q : Option (Nat × Nat)) :
    outdated ⟨[a], p⟩ ⟨[b], q⟩ = true := by
  unfold outdated key padTo
  simp [lexLt, h]

end AetherVaultFormal.UpdateCheck
