/-!
# `av_plugin_sdk.certificate.result_of`: `complete` is impossible with an open, excepted or unchecked item
-/

namespace AetherVaultFormal.MigrationCertificate

/-- `answers` are (done, total) of transfer, verification and meaning. -/
def complete (answers : List (Nat × Nat)) (openPoints exceptions : Nat) : Bool :=
  openPoints == 0 && exceptions == 0 && answers.all (fun a => a.1 == a.2)

theorem complete_iff (answers : List (Nat × Nat)) (o e : Nat) :
    complete answers o e = true ↔ o = 0 ∧ e = 0 ∧ ∀ a ∈ answers, a.1 = a.2 := by
  simp [complete, List.all_eq_true, and_assoc]

theorem open_is_never_complete (answers : List (Nat × Nat)) (o e : Nat) (h : 0 < o) : complete answers o e = false := by
  have : o ≠ 0 := by omega
  simp [complete, this]

theorem unchecked_is_never_complete (answers : List (Nat × Nat)) (o e : Nat) (a : Nat × Nat) (hin : a ∈ answers)
    (hne : a.1 ≠ a.2) : complete answers o e = false := by
  cases h : complete answers o e
  · rfl
  · exact absurd (((complete_iff answers o e).mp h).2.2 a hin) hne

/-- A certificate is what was signed plus the names that may be shown. -/
structure Document where
  body : String
  names : List (String × String)

def hide (d : Document) : Document := { d with names := [] }

theorem hiding_keeps_what_is_signed (d : Document) : (hide d).body = d.body := rfl

end AetherVaultFormal.MigrationCertificate
