import AetherVaultFormal.DriverServe

/-!
# Whole system: every interleaving of reads, downloads and eviction

The state is one serving state and one count of running reads per piece. Each step is atomic: a download event on one
piece, a read taking or returning a lease, an eviction or an unmount. A leased piece is never evicted, so what a read
uses cannot change under it.
-/

namespace AetherVaultFormal.DriverConcurrent

structure Slot where
  serve : DriverServe.State
  leases : Nat

structure State where
  slot : Nat → Slot
  mounted : Bool

inductive Step
  | net (piece : Nat) (event : DriverServe.Event)
  | acquire (piece : Nat)
  | release (piece : Nat)
  | unmount

def set (s : State) (i : Nat) (v : Slot) : State := { s with slot := fun j => if j = i then v else s.slot j }

/-- `key i` is the digest the mounted commit names for piece `i`. -/
def step (key : Nat → Nat) (s : State) : Step → State
  | .net i e =>
    if (s.slot i).leases = 0 then set s i ⟨DriverServe.step (key i) (s.slot i).serve e, 0⟩ else s
  | .acquire i =>
    if s.mounted = true ∧ DriverServe.canServe (s.slot i).serve = true then set s i ⟨(s.slot i).serve, (s.slot i).leases + 1⟩ else s
  | .release i => set s i ⟨(s.slot i).serve, (s.slot i).leases - 1⟩
  | .unmount => { s with mounted := false }

def init : State := ⟨fun _ => ⟨DriverServe.init, 0⟩, true⟩

/-- Every piece is sound, and every piece in use is ready. -/
def Inv (key : Nat → Nat) (s : State) : Prop :=
  ∀ i, DriverServe.Inv (key i) (s.slot i).serve ∧ (0 < (s.slot i).leases → (s.slot i).serve.phase = .ready)

theorem init_inv (key : Nat → Nat) : Inv key init := by
  intro i
  exact ⟨DriverServe.init_inv _, fun h => absurd h (by simp [init])⟩

theorem step_inv (key : Nat → Nat) (s : State) (x : Step) (h : Inv key s) : Inv key (step key s x) := by
  intro j
  cases x with
  | net i e =>
    simp only [step]
    split
    · by_cases hj : j = i
      · subst hj
        simp only [set, ite_true]
        exact ⟨DriverServe.step_inv _ _ _ (h j).1, fun p => absurd p (by simp)⟩
      · simpa [set, hj] using h j
    · exact h j
  | acquire i =>
    simp only [step]
    split
    · rename_i ok
      by_cases hj : j = i
      · subst hj
        simp only [set, ite_true]
        refine ⟨(h j).1, fun _ => ?_⟩
        simpa [DriverServe.canServe] using ok.2
      · simpa [set, hj] using h j
    · exact h j
  | release i =>
    by_cases hj : j = i
    · subst hj
      simp only [step, set, ite_true]
      exact ⟨(h j).1, fun p => (h j).2 (by omega)⟩
    · simpa [step, set, hj] using h j
  | unmount => simpa [step] using h j

def run (key : Nat → Nat) : State → List Step → State
  | s, [] => s
  | s, x :: xs => run key (step key s x) xs

theorem run_inv (key : Nat → Nat) (xs : List Step) : ∀ s, Inv key s → Inv key (run key s xs) := by
  induction xs with
  | nil => intro s h; exact h
  | cons x xs ih => intro s h; exact ih _ (step_inv key s x h)

/-- In every reachable state, a piece a read is using holds the committed bytes. -/
theorem used_pieces_are_committed (key : Nat → Nat) (xs : List Step) (i : Nat)
    (used : 0 < ((run key init xs).slot i).leases) :
    ((run key init xs).slot i).serve.content = some (key i) := by
  have inv := run_inv key xs _ (init_inv key) i
  exact inv.1 (inv.2 used)

/-- Nothing is freed or replaced while a read uses it. -/
theorem leased_is_untouched (key : Nat → Nat) (s : State) (i : Nat) (e : DriverServe.Event) (h : 0 < (s.slot i).leases) :
    step key s (.net i e) = s := by
  simp [step, Nat.ne_of_gt h]

theorem no_read_starts_after_unmount (key : Nat → Nat) (s : State) (i : Nat) (h : s.mounted = false) :
    step key s (.acquire i) = s := by
  simp [step, h]

-- a piece really gets leased, so the theorems about leased pieces speak of something
example : ((run (fun _ => 7) init [.net 0 .fetch, .net 0 (.arrive 7), .net 0 .check, .acquire 0]).slot 0).leases = 1 := by decide

end AetherVaultFormal.DriverConcurrent
