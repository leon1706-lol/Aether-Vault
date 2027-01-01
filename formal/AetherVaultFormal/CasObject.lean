import Mathlib.Data.List.Sort
import Mathlib.Data.String.Basic

/-!
# `canonical.canonical_bytes`, `canonical.object_id`, `signing.verify_object`

A document is a list of `(key, value)` entries. The canonical form drops the excluded keys and sorts the rest by key;
`object_id` is a hash of its rendering. The id excludes nothing (`ex = []`), so it covers the signature; the signature check
uses `ex = ["signature"]`. The hash is abstract: `verify` is "the id matches".
-/

namespace AetherVaultFormal.CasObject

abbrev Doc := List (String × Nat)

def keyLe (a b : String × Nat) : Prop := a.1 ≤ b.1

instance : DecidableRel keyLe := fun a b => inferInstanceAs (Decidable (a.1 ≤ b.1))

def canonical (ex : List String) (d : Doc) : Doc :=
  (d.filter fun p => !ex.contains p.1).insertionSort keyLe

/-- `json.dumps(canon, sort_keys=True)`: `{"k": v, ...}`. -/
def render (d : Doc) : String :=
  "{" ++ ", ".intercalate (d.map fun p => "\"" ++ p.1 ++ "\": " ++ toString p.2) ++ "}"

def bytes (ex : List String) (d : Doc) : String := render (canonical ex d)

theorem excluded_absent (ex : List String) (d : Doc) : ∀ p ∈ canonical ex d, p.1 ∉ ex := by
  intro p hp
  have := (List.perm_insertionSort keyLe _).mem_iff.mp hp
  simp [List.mem_filter, List.contains_iff_mem] at this
  exact this.2

theorem canonical_perm_invariant (ex : List String) (d d' : Doc) (h : d.Perm d') :
    (canonical ex d).Perm (canonical ex d') := by
  unfold canonical
  exact ((List.perm_insertionSort keyLe _).trans ((h.filter _).trans (List.perm_insertionSort keyLe _).symm))

theorem canonical_same_entries (ex : List String) (d : Doc) : ∀ p, p ∈ canonical ex d ↔ p ∈ d ∧ p.1 ∉ ex := by
  intro p
  unfold canonical
  rw [(List.perm_insertionSort keyLe _).mem_iff]
  simp [List.mem_filter, List.contains_iff_mem]

/-- The canonical form ignores whatever the excluded keys hold: documents that agree off those keys agree. -/
theorem excluded_entries_do_not_matter (ex : List String) (d d' : Doc)
    (h : d.filter (fun p => !ex.contains p.1) = d'.filter (fun p => !ex.contains p.1)) : canonical ex d = canonical ex d' := by
  unfold canonical; rw [h]

theorem canonical_idempotent_entries (ex : List String) (d : Doc) :
    (canonical ex (canonical ex d)).Perm (canonical ex d) := by
  unfold canonical
  refine (List.perm_insertionSort keyLe _).trans ?_
  have : ((d.filter fun p => !ex.contains p.1).insertionSort keyLe).filter (fun p => !ex.contains p.1) =
      (d.filter fun p => !ex.contains p.1).insertionSort keyLe := by
    rw [List.filter_eq_self]
    intro p hp
    have := (List.perm_insertionSort keyLe _).mem_iff.mp hp
    simpa using (List.mem_filter.mp this).2
  rw [this]

/-- `object_id`/`verify_object`: with an abstract hash `h`, a document verifies against an id iff the id is the hash
of its canonical bytes. -/
def verify (h : String → String) (ex : List String) (d : Doc) (oid : String) : Bool := h (bytes ex d) == oid

theorem verify_iff_id_matches (h : String → String) (ex : List String) (d : Doc) (oid : String) :
    verify h ex d oid = true ↔ oid = h (bytes ex d) := by
  unfold verify
  rw [beq_iff_eq]
  exact eq_comm

theorem same_canonical_same_id (h : String → String) (ex : List String) (d d' : Doc) (e : canonical ex d = canonical ex d') :
    h (bytes ex d) = h (bytes ex d') := by
  simp [bytes, e]

end AetherVaultFormal.CasObject
