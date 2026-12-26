import AetherVaultFormal.DriverReadPlan
import AetherVaultFormal.DriverServe

/-!
# Whole system: every successful read returns the bytes of the mounted commit

A mounted file is a list of pieces. Each piece has its own `DriverServe` history: whatever the cache, the registry, a
paired computer, the group cache, a hot copy or the kernel path delivered, in any order. The check compares the digest of
the delivered bytes with the digest the commit names. The digest is an abstract injective function, the standard stand-in
for a collision-free hash.
-/

namespace AetherVaultFormal.DriverEndToEnd

variable {α : Type}

/-- What one piece went through: the bytes delivered last, and the events of the serving rule. -/
structure Piece (α : Type) where
  buffer : List α
  events : List DriverServe.Event

/-- The serving state reached for a piece whose committed bytes are `real`. -/
def state (hash : List α → Nat) (real : List α) (p : Piece α) : DriverServe.State :=
  DriverServe.run (hash real) DriverServe.init p.events

/-- A piece is faithful when the digest in the serving state is the digest of the bytes actually held. -/
def Faithful (hash : List α → Nat) (real : List α) (p : Piece α) : Prop :=
  (state hash real p).content = some (hash p.buffer)

theorem served_bytes_are_committed (hash : List α → Nat) (inj : Function.Injective hash) (real : List α) (p : Piece α)
    (held : Faithful hash real p) (served : DriverServe.canServe (state hash real p) = true) : p.buffer = real := by
  have verified := DriverServe.served_implies_verified (hash real) p.events served
  unfold Faithful state at held
  rw [verified] at held
  exact inj (Option.some.inj held).symm

theorem apply_congr (a b : List (List α)) (es : List (Nat × Nat × Nat)) (h : ∀ e ∈ es, a.getD e.1 [] = b.getD e.1 []) :
    DriverReadPlan.apply a es = DriverReadPlan.apply b es := by
  induction es with
  | nil => rfl
  | cons e es ih =>
    have head := h e (List.mem_cons_self ..)
    have tail := ih (fun x hx => h x (List.mem_cons_of_mem _ hx))
    simp only [DriverReadPlan.apply, List.flatMap_cons] at tail ⊢
    rw [head, tail]

/-- The read of `len` bytes at `off` from whatever the buffers hold equals the same slice of the committed file, as soon
    as every piece the plan touches may be served. -/
theorem every_read_is_the_commit (hash : List α → Nat) (inj : Function.Injective hash) (file : List (List α))
    (held : List (Piece α)) (off len : Nat)
    (ready : ∀ e ∈ DriverReadPlan.plan (file.map List.length) off len,
      ∃ p, held[e.1]? = some p ∧ Faithful hash (file.getD e.1 []) p ∧
        DriverServe.canServe (state hash (file.getD e.1 []) p) = true) :
    DriverReadPlan.apply (held.map Piece.buffer) (DriverReadPlan.plan (file.map List.length) off len)
      = ((file.flatten).drop off).take len := by
  rw [apply_congr (held.map Piece.buffer) file, DriverReadPlan.plan_correct]
  intro e he
  obtain ⟨p, at_index, faithful, served⟩ := ready e he
  have same := served_bytes_are_committed hash inj _ p faithful served
  simp [List.getD_eq_getElem?_getD, at_index, same]

/-- The assumptions can be met: a piece that was fetched, delivered and checked is served. -/
example : DriverServe.canServe (state (fun l : List Nat => l.sum) [1, 2] ⟨[1, 2], [.fetch, .arrive 3, .check]⟩) = true := by
  decide

end AetherVaultFormal.DriverEndToEnd
