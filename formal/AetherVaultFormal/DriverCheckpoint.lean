/-!
# `av_driver.rules.checkpoint`: what a checkpoint folder commits

Only files that are finished and not yet committed are chosen, the shards of one model go together, the same version of a file
is chosen at most once after a successful commit, and a failed commit leaves everything to be chosen again.
-/

namespace AetherVaultFormal.DriverCheckpoint

/-- One file of the folder: its path, its version, and whether it is finished. -/
structure File where
  path : Nat
  version : Nat
  ready : Bool
deriving Repr, DecidableEq

abbrev Done := List (Nat × Nat)

def isNew (done : Done) (f : File) : Bool := !done.contains (f.path, f.version)

def unitReady (files : List File) (unit : List Nat) : Bool := unit.all (fun p => files.any (fun f => f.path == p && f.ready))

def units (files : List File) (groups : List (List Nat)) : List (List Nat) :=
  groups ++ ((files.map (·.path)).filter (fun p => !groups.flatten.contains p)).map (fun p => [p])

def chosen (files : List File) (groups : List (List Nat)) (done : Done) (f : File) : Bool :=
  isNew done f && (units files groups).any (fun u => u.contains f.path && unitReady files u)

def choose (files : List File) (groups : List (List Nat)) (done : Done) : List File := files.filter (chosen files groups done)

/-- What is remembered afterwards: only a successful commit changes anything. -/
def mark (done : Done) (picked : List File) (ok : Bool) : Done :=
  if ok then done ++ picked.map (fun f => (f.path, f.version)) else done

/-- The paths of a folder are distinct. -/
def Distinct (files : List File) : Prop := ∀ a ∈ files, ∀ b ∈ files, a.path = b.path → a = b

theorem chosen_is_finished_and_new (files : List File) (groups : List (List Nat)) (done : Done) (hd : Distinct files) (f : File)
    (h : f ∈ choose files groups done) : f.ready = true ∧ (f.path, f.version) ∉ done := by
  obtain ⟨hf, hc⟩ := List.mem_filter.mp h
  simp only [chosen, Bool.and_eq_true, List.any_eq_true] at hc
  obtain ⟨hn, u, _, hu, hr⟩ := hc
  refine ⟨?_, by simpa [isNew] using hn⟩
  simp only [unitReady, List.all_eq_true, List.any_eq_true, Bool.and_eq_true, beq_iff_eq] at hr
  obtain ⟨g, hg, hp, hready⟩ := hr f.path (by simpa using hu)
  rwa [hd g hg f hf hp] at hready

/-- A sharded model is committed whole: with one new shard chosen through its group, every new shard of the group is. -/
theorem shards_go_together (files : List File) (groups : List (List Nat)) (done : Done) (u : List Nat) (hu : u ∈ groups)
    (hr : unitReady files u = true) (f : File) (hf : f ∈ files) (hp : f.path ∈ u) (hn : isNew done f = true) :
    f ∈ choose files groups done := by
  refine List.mem_filter.mpr ⟨hf, ?_⟩
  simp only [chosen, hn, Bool.true_and, List.any_eq_true, Bool.and_eq_true]
  exact ⟨u, List.mem_append_left _ hu, by simpa using hp, hr⟩

theorem committed_once (files : List File) (groups : List (List Nat)) (done : Done) (f : File) (h : f ∈ choose files groups done) :
    f ∉ choose files groups (mark done (choose files groups done) true) := by
  intro again
  have hc := (List.mem_filter.mp again).2
  simp only [chosen, isNew, Bool.and_eq_true, Bool.not_eq_true'] at hc
  have : (mark done (choose files groups done) true).contains (f.path, f.version) = true := by
    simp only [mark, if_true, List.contains_iff_mem, List.mem_append, List.mem_map]
    exact Or.inr ⟨f, h, rfl⟩
  rw [this] at hc
  exact absurd hc.1 (by decide)

theorem failed_commit_loses_nothing (files : List File) (groups : List (List Nat)) (done : Done) (picked : List File) :
    choose files groups (mark done picked false) = choose files groups done := rfl

example : (choose [⟨1, 1, true⟩, ⟨2, 1, false⟩, ⟨3, 1, true⟩] [[1, 2]] []).map (·.path) = [3] := by decide

end AetherVaultFormal.DriverCheckpoint
