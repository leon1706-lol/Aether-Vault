/-!
# `av_driver.rules.ovjournal`: the overlay's journal and recovery after a crash

The journal is a list of records: `(0, a)` is one step of an operation, `(1, _)` ends the operation. Recovery applies the steps
of an operation only when its end record is present. A crash can cut the log anywhere, so whatever follows the last end record
is dropped. Consequences proved here: a cut log recovers to the operations that were finished before the cut, never a part of one;
more log never loses finished operations; and rewriting the journal in its recovered form changes nothing, so recovering twice
gives what recovering once gives.
-/

namespace AetherVaultFormal.DriverJournal

abbrev Rec := Nat × Nat

/-- State: finished steps, and the steps of the operation in progress. -/
def step (s : List Nat × List Nat) (r : Rec) : List Nat × List Nat :=
  if r.1 = 1 then (s.1 ++ s.2, []) else (s.1, s.2 ++ [r.2])

def recover (log : List Rec) : List Nat := (log.foldl step ([], [])).1

/-- The journal rewritten after recovery: each recovered step as its own finished operation. -/
def canon (log : List Rec) : List Rec := (recover log).flatMap (fun a => [(0, a), (1, 0)])

theorem fold_pending (s : List Nat × List Nat) (as : List Nat) : ((as.map (fun a => ((0, a) : Rec))).foldl step s).1 = s.1 := by
  induction as generalizing s with
  | nil => rfl
  | cons a rest ih => simp only [List.map_cons, List.foldl_cons, step]; simp; exact ih _

/-- A torn tail (steps with no end record) never changes what is recovered. -/
theorem torn_tail_ignored (log : List Rec) (as : List Nat) : recover (log ++ as.map (fun a => ((0, a) : Rec))) = recover log := by
  unfold recover; rw [List.foldl_append]; exact fold_pending _ as

theorem prefix_grows (s : List Nat × List Nat) (qs : List Rec) : s.1 <+: (qs.foldl step s).1 := by
  induction qs generalizing s with
  | nil => exact List.prefix_refl _
  | cons r rest ih =>
    simp only [List.foldl_cons]
    refine List.IsPrefix.trans ?_ (ih _)
    unfold step; split
    · exact List.prefix_append _ _
    · exact List.prefix_refl _

/-- Finished operations are never lost when more is written. -/
theorem finished_never_lost (p q : List Rec) : recover p <+: recover (p ++ q) := by
  unfold recover; rw [List.foldl_append]; exact prefix_grows _ q

theorem canon_fold (l : List Nat) (d : List Nat) :
    (l.flatMap (fun a => [((0, a) : Rec), (1, 0)])).foldl step (d, []) = (d ++ l, []) := by
  induction l generalizing d with
  | nil => simp
  | cons a rest ih =>
    have := ih (d ++ [a])
    simp [List.flatMap_cons, step]
    simpa using this

theorem recover_canon (log : List Rec) : recover (canon log) = recover log := by
  unfold canon recover
  have := canon_fold (log.foldl step ([], [])).1 []
  simp only [List.nil_append] at this
  rw [this]

/-- Recovering, rewriting and recovering again gives the same as recovering once. -/
theorem recovery_idempotent (log : List Rec) : canon (canon log) = canon log := by
  unfold canon
  have h : recover (canon log) = recover log := recover_canon log
  unfold canon at h
  rw [h]

example : recover [(0, 1), (0, 2), (1, 0), (0, 3)] = [1, 2] := by decide
example : recover [(0, 1), (1, 0), (1, 0), (0, 4), (0, 5), (1, 0)] = [1, 4, 5] := by decide

end AetherVaultFormal.DriverJournal
