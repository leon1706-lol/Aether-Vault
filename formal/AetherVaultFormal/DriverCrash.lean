import Mathlib.Data.List.Basic

/-!
# Whole system: a crash at any step

The commit writer stores objects, then the commit, then moves the branch; the branch move is the only step that changes
what a reader sees. The cache writes a partial file, checks it and only then renames it. A crash is a prefix of the
steps.
-/

namespace AetherVaultFormal.DriverCrash

structure Repo where
  objects : List Nat
  tip : List Nat          -- the objects the branch's commit needs
  checked : List Nat      -- cache entries that passed their hash check
  partFiles : List Nat    -- cache files not yet checked

inductive Op
  | put (object : Nat)
  | move (need : List Nat)     -- only taken when every needed object is stored
  | download (object : Nat)
  | verify (object : Nat)

def step (r : Repo) : Op → Repo
  | .put o => { r with objects := o :: r.objects }
  | .move need => if ∀ o ∈ need, o ∈ r.objects then { r with tip := need } else r
  | .download o => { r with partFiles := o :: r.partFiles }
  | .verify o => if o ∈ r.partFiles then { r with checked := o :: r.checked, partFiles := r.partFiles.erase o } else r

def run : Repo → List Op → Repo
  | r, [] => r
  | r, x :: xs => run (step r x) xs

/-- Every object the branch needs is stored. -/
def Sound (r : Repo) : Prop := ∀ o ∈ r.tip, o ∈ r.objects

theorem step_sound (r : Repo) (x : Op) (h : Sound r) : Sound (step r x) := by
  cases x with
  | put o => intro y hy; exact List.mem_cons_of_mem _ (h y hy)
  | move need =>
    simp only [step]
    split
    · rename_i all
      intro y hy
      exact all y hy
    · exact h
  | download o => exact h
  | verify o =>
    simp only [step]
    split <;> exact h

/-- After a crash at any point the repository is complete. -/
theorem sound_after_any_crash (ops : List Op) (n : Nat) : ∀ r, Sound r → Sound (run r (ops.take n)) := by
  induction ops generalizing n with
  | nil => intro r h; simpa [run] using h
  | cons x xs ih =>
    intro r h
    cases n with
    | zero => simpa [run] using h
    | succ n => simpa [run] using ih n _ (step_sound r x h)

theorem only_a_move_changes_the_tip (r : Repo) (x : Op) (h : (step r x).tip ≠ r.tip) : ∃ need, x = .move need := by
  cases x with
  | move need => exact ⟨need, rfl⟩
  | put o => exact absurd rfl h
  | download o => exact absurd rfl h
  | verify o =>
    refine absurd ?_ h
    simp only [step]
    split <;> rfl

/-- The branch shows either what it showed or one complete new commit, never a mixture. -/
theorem old_or_new (r : Repo) (need : List Nat) :
    (step r (.move need)).tip = r.tip ∨ (step r (.move need)).tip = need ∧ ∀ o ∈ need, o ∈ r.objects := by
  simp only [step]
  split
  · rename_i all
    exact Or.inr ⟨rfl, all⟩
  · exact Or.inl rfl

/-- Nothing counts as verified because it was downloaded. -/
theorem download_verifies_nothing (r : Repo) (o : Nat) : (step r (.download o)).checked = r.checked := rfl

-- a sound repository and a move that is taken
example : Sound ⟨[], [], [], []⟩ ∧ (run ⟨[], [], [], []⟩ [.put 1, .move [1]]).tip = [1] := by
  refine ⟨by simp [Sound], by decide⟩

end AetherVaultFormal.DriverCrash
