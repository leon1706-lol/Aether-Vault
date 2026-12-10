import AetherVaultFormal.CasObject

/-!
# `signing.canonical_commit_bytes`, `fingerprint`, `verify_signature` decision

The signed bytes are the canonical form of the commit minus `signature`. `fingerprint` renders the first 16 hex
characters of a key digest as four groups of four joined by `:`. The verification decision, with the cryptography
abstracted as flags, never raises for an unsigned commit: it reports `unsigned`.
-/

namespace AetherVaultFormal.SigningCanonical

open CasObject

def signedBytes (d : Doc) : String := bytes ["signature"] d

/-- The signature entry does not influence the signed bytes. -/
theorem signature_field_excluded (d : Doc) (v : Nat) :
    canonical ["signature"] (("signature", v) :: d) = canonical ["signature"] d := by
  apply excluded_entries_do_not_matter
  simp [List.filter, List.contains_iff_mem]

theorem signature_in_the_middle_excluded (d1 d2 : Doc) (v : Nat) :
    canonical ["signature"] (d1 ++ ("signature", v) :: d2) = canonical ["signature"] (d1 ++ d2) := by
  apply excluded_entries_do_not_matter
  simp [List.filter_append, List.filter, List.contains_iff_mem]

/-- Any other entry is part of the signed form. -/
theorem field_in_signed_form (d : Doc) (k : String) (v : Nat) (hk : k ≠ "signature") :
    (k, v) ∈ canonical ["signature"] ((k, v) :: d) := by
  rw [canonical_same_entries]
  simp [hk]

theorem field_change_changes_canonical (d : Doc) (k : String) (v w : Nat) (hk : k ≠ "signature") (hvw : v ≠ w)
    (hnodup : ((k, v) :: d).map Prod.fst |>.Nodup) :
    (k, v) ∈ canonical ["signature"] ((k, v) :: d) ∧ (k, v) ∉ canonical ["signature"] ((k, w) :: d) := by
  refine ⟨field_in_signed_form d k v hk, ?_⟩
  rw [canonical_same_entries]
  intro h
  simp only [List.mem_cons] at h
  rcases h.1 with e | e
  · exact hvw (by simpa using e)
  · have hm : k ∈ d.map Prod.fst := List.mem_map.mpr ⟨(k, v), e, rfl⟩
    rw [List.map_cons, List.nodup_cons] at hnodup
    exact hnodup.1 hm

inductive Verdict
  | unsigned
  | unsupportedAlgo
  | malformedKey
  | malformedSignature
  | mismatch
  | verified
  deriving DecidableEq

/-- `verify_signature` with each check as a flag (in the order the Python tests them). -/
def decide' (hasSig algoOk keyOk sigOk valid : Bool) : Verdict :=
  if !hasSig then .unsigned
  else if !algoOk then .unsupportedAlgo
  else if !keyOk then .malformedKey
  else if !sigOk then .malformedSignature
  else if !valid then .mismatch
  else .verified

theorem unsigned_is_valid_unsigned (a b c d : Bool) : decide' false a b c d = .unsigned := rfl

theorem verified_iff_every_check_passes (a b c d : Bool) :
    decide' true a b c d = .verified ↔ a = true ∧ b = true ∧ c = true ∧ d = true := by
  cases a <;> cases b <;> cases c <;> cases d <;> simp [decide']

theorem tampered_never_verifies (a b c : Bool) : decide' true a b c false ≠ .verified := by
  cases a <;> cases b <;> cases c <;> simp [decide']

def fingerprint (digest : List Char) : List Char :=
  digest.take 4 ++ ':' :: (digest.drop 4).take 4 ++ ':' :: (digest.drop 8).take 4 ++ ':' :: (digest.drop 12).take 4

theorem fingerprint_length (d : List Char) (h : 16 ≤ d.length) : (fingerprint d).length = 19 := by
  simp [fingerprint]
  omega

end AetherVaultFormal.SigningCanonical
