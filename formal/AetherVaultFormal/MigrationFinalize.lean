/-!
# `av_integrations.rules.journal.to_write`: a finalise that stopped after any number of refs and is run again ends
with exactly the refs of an uninterrupted one
-/

namespace AetherVaultFormal.MigrationFinalize

abbrev Refs := Nat → Nat

def write (refs : Refs) (move : Nat × Nat) : Refs := fun r => if r = move.1 then move.2 else refs r

def apply (refs : Refs) (moves : List (Nat × Nat)) : Refs := moves.foldl write refs

def toWrite (refs : Refs) (moves : List (Nat × Nat)) : List (Nat × Nat) := moves.filter (fun m => refs m.1 != m.2)

theorem apply_other (moves : List (Nat × Nat)) (refs : Refs) (r : Nat) (h : ∀ m ∈ moves, m.1 ≠ r) :
    apply refs moves r = refs r := by
  induction moves generalizing refs with
  | nil => rfl
  | cons m rest ih =>
    have hm : r ≠ m.1 := fun e => h m List.mem_cons_self e.symm
    have := ih (write refs m) (fun x hx => h x (List.mem_cons_of_mem _ hx))
    simpa [apply, write, hm] using this

theorem apply_mem (moves : List (Nat × Nat)) (refs : Refs) (hn : (moves.map Prod.fst).Nodup)
    (m : Nat × Nat) (hm : m ∈ moves) : apply refs moves m.1 = m.2 := by
  induction moves generalizing refs with
  | nil => simp at hm
  | cons a rest ih =>
    rw [List.map_cons, List.nodup_cons] at hn
    rcases List.mem_cons.mp hm with rfl | h
    · have hr : ∀ x ∈ rest, x.1 ≠ m.1 := fun x hx e => hn.1 (e ▸ List.mem_map_of_mem hx)
      have := apply_other rest (write refs m) m.1 hr
      simpa [apply, write] using this
    · exact ih (write refs a) hn.2 h

/-- Writing only what differs gives the same refs as writing everything. -/
theorem apply_toWrite (moves : List (Nat × Nat)) (refs : Refs) (hn : (moves.map Prod.fst).Nodup) :
    apply refs (toWrite refs moves) = apply refs moves := by
  funext r
  have hsub : ((toWrite refs moves).map Prod.fst).Nodup := (List.filter_sublist.map _).nodup hn
  by_cases h : ∃ m ∈ moves, m.1 = r
  · obtain ⟨m, hm, rfl⟩ := h
    rw [apply_mem moves refs hn m hm]
    by_cases hd : refs m.1 = m.2
    · rw [apply_other]
      · exact hd
      · intro x hx e
        have hx' := List.mem_filter.mp hx
        have h1 := apply_mem moves refs hn x hx'.1
        have h2 := apply_mem moves refs hn m hm
        rw [e, h2] at h1
        rw [e, ← h1, hd] at hx'
        simp at hx'
    · exact apply_mem _ refs hsub m (List.mem_filter.mpr ⟨hm, by simpa using hd⟩)
  · have hr : ∀ m ∈ moves, m.1 ≠ r := fun m hm e => h ⟨m, hm, e⟩
    rw [apply_other _ _ _ hr, apply_other]
    exact fun m hm => hr m (List.mem_filter.mp hm).1

/-- A stop after `k` writes and a second run end where an uninterrupted run ends. -/
theorem resumed (moves : List (Nat × Nat)) (refs : Refs) (k : Nat) (hn : (moves.map Prod.fst).Nodup) :
    apply (apply refs (moves.take k)) (toWrite (apply refs (moves.take k)) moves) = apply refs moves := by
  rw [apply_toWrite moves _ hn]
  funext r
  by_cases h : ∃ m ∈ moves, m.1 = r
  · obtain ⟨m, hm, rfl⟩ := h
    rw [apply_mem moves _ hn m hm, apply_mem moves refs hn m hm]
  · have hr : ∀ m ∈ moves, m.1 ≠ r := fun m hm e => h ⟨m, hm, e⟩
    rw [apply_other _ _ _ hr, apply_other _ _ _ hr,
      apply_other _ _ _ (fun m hm => hr m ((List.take_sublist _ _).subset hm))]

end AetherVaultFormal.MigrationFinalize
