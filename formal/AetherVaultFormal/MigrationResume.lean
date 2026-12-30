/-!
# `av_integrations.rules.journal.still_to_do`: however often a migration stops and starts again, no revision is
imported twice, and a run that is not stopped leaves none out
-/

namespace AetherVaultFormal.MigrationResume

def stillToDo (order done : List Nat) : List Nat := order.filter (fun r => !done.contains r)

/-- One run that stops after `k` of what is left. -/
def attempt (order done : List Nat) (k : Nat) : List Nat := done ++ (stillToDo order done).take k

/-- Any number of runs, each stopped wherever it was. -/
def attempts (order : List Nat) : List Nat → List Nat → List Nat
  | done, [] => done
  | done, k :: ks => attempts order (attempt order done k) ks

theorem attempt_nodup (order done : List Nat) (k : Nat) (ho : order.Nodup) (hd : done.Nodup) :
    (attempt order done k).Nodup := by
  unfold attempt
  refine List.nodup_append.mpr ⟨hd, ?_, ?_⟩
  · exact (List.Sublist.trans (List.take_sublist _ _) List.filter_sublist).nodup ho
  · intro a ha b hb hab
    have hb' := List.mem_filter.mp ((List.take_sublist _ _).subset hb)
    subst hab
    simp [ha] at hb'

theorem never_twice (order : List Nat) (ks done : List Nat) (ho : order.Nodup) (hd : done.Nodup) :
    (attempts order done ks).Nodup := by
  induction ks generalizing done with
  | nil => exact hd
  | cons k ks ih => exact ih _ (attempt_nodup order done k ho hd)

theorem full_run_covers (order done : List Nat) (k : Nat) (hk : (stillToDo order done).length ≤ k) :
    ∀ r ∈ order, r ∈ attempt order done k := by
  intro r hr
  unfold attempt
  rw [List.take_of_length_le hk, List.mem_append]
  by_cases h : r ∈ done
  · exact Or.inl h
  · exact Or.inr (List.mem_filter.mpr ⟨hr, by simp [h]⟩)

end AetherVaultFormal.MigrationResume
