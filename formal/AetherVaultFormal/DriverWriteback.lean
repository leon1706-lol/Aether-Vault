/-!
# `av_driver.rules.writeback`: when to commit, a moved branch, and unsent data
-/

namespace AetherVaultFormal.DriverWriteback

def fast : Nat := 0
def merge : Nat := 1
def conflict : Nat := 2

def overlaps (ours theirs : List String) : Bool := ours.any (fun p => decide (p ∈ theirs))

def decideMove (moved : Bool) (ours theirs : List String) : Nat :=
  if moved then (if overlaps ours theirs then conflict else merge) else fast

def due (quiet settle pending group : Nat) : Bool := decide (pending ≥ group) || decide (quiet ≥ settle)

def mayWrite (unsent incoming limit : Nat) : Bool := unsent == 0 || decide (unsent + incoming ≤ limit)

def loc : Nat := 0
def committed : Nat := 1
def uploaded : Nat := 2
def write : Nat := 0
def commit : Nat := 1
def sent : Nat := 2

def advance (state event : Nat) : Nat :=
  if event == write then loc
  else if event == commit && state == loc then committed
  else if event == sent && state == committed then uploaded
  else state

/-- Replaying our changes on the registry's tip only happens when no file was changed on both sides. -/
theorem a_merge_keeps_both_sides (ours theirs : List String) (h : decideMove true ours theirs = merge) :
    ∀ p ∈ ours, p ∉ theirs := by
  intro p hp hq
  have o : overlaps ours theirs = true := by
    simp only [overlaps, List.any_eq_true, decide_eq_true_eq]
    exact ⟨p, hp, hq⟩
  simp [decideMove, o, conflict, merge] at h

/-- A file changed on both sides is always reported, never written over. -/
theorem the_same_file_on_both_sides_is_a_conflict (ours theirs : List String) (p : String) (hp : p ∈ ours)
    (hq : p ∈ theirs) : decideMove true ours theirs = conflict := by
  have o : overlaps ours theirs = true := by
    simp only [overlaps, List.any_eq_true, decide_eq_true_eq]
    exact ⟨p, hp, hq⟩
  simp [decideMove, o]

/-- Data is only ever reported as uploaded after it was committed and then sent. -/
theorem uploaded_only_after_commit (state event : Nat) (h : advance state event = uploaded)
    (before : state ≠ uploaded) : state = committed ∧ event = sent := by
  unfold advance at h
  split at h
  · simp [loc, uploaded] at h
  · split at h
    · simp [committed, uploaded] at h
    · split at h
      · next hs =>
        simp only [Bool.and_eq_true, beq_iff_eq] at hs
        exact ⟨hs.2, hs.1⟩
      · exact absurd h before

/-- A new write makes a file unsent again, whatever it was. -/
theorem a_write_is_never_counted_as_sent (state : Nat) : advance state write = loc := by
  simp [advance]

/-- The limit holds for everything that waits, and writing never deadlocks on one large file. -/
theorem unsent_stays_within_the_limit (unsent incoming limit : Nat) (h : mayWrite unsent incoming limit = true)
    (some_waiting : unsent ≠ 0) : unsent + incoming ≤ limit := by
  simpa [mayWrite, some_waiting] using h

theorem writing_never_deadlocks (incoming limit : Nat) : mayWrite 0 incoming limit = true := by
  simp [mayWrite]

/-- A full group is committed even while writing goes on. -/
theorem a_large_group_is_not_held_back (quiet settle pending group : Nat) (h : group ≤ pending) :
    due quiet settle pending group = true := by
  simp [due, h]

example : decideMove true ["a"] ["b"] = merge := by decide

end AetherVaultFormal.DriverWriteback
