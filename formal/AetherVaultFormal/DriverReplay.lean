/-!
# `av_driver.rules.replay`: learned loading

A prediction names only parts of the mounted commit, each once, only parts that earlier runs read often enough, and together
they fit in the prefetch budget. It is a list of names: it can change when bytes arrive, never which bytes a read returns.
-/

namespace AetherVaultFormal.DriverReplay

abbrev Sizes := List (Nat × Nat)

def size? (sizes : Sizes) (k : Nat) : Option Nat := (sizes.find? (fun p => p.1 == k)).map (·.2)

def seen (runs : List (List Nat)) (k : Nat) : Nat := (runs.filter (fun r => r.contains k)).length

structure State where
  out : List Nat := []
  spent : Nat := 0
deriving Repr

def step (runs : List (List Nat)) (sizes : Sizes) (budget minRuns : Nat) (s : State) (k : Nat) : State :=
  match size? sizes k with
  | none => s
  | some n =>
    if s.out.contains k || decide (seen runs k < minRuns) || decide (budget < s.spent + n) then s
    else ⟨s.out ++ [k], s.spent + n⟩

/-- The latest run's order comes first. -/
def predict (runs : List (List Nat)) (sizes : Sizes) (budget minRuns : Nat) : State :=
  runs.reverse.flatten.foldl (step runs sizes budget minRuns) {}

def stillUseful (used predicted : Nat) : Bool := decide (predicted * 60 ≤ used * 100)

def cost (sizes : Sizes) (l : List Nat) : Nat := (l.map (fun k => (size? sizes k).getD 0)).sum

/-- What every state of the fold satisfies. -/
structure Good (runs : List (List Nat)) (sizes : Sizes) (budget minRuns : Nat) (s : State) : Prop where
  inCommit : ∀ k ∈ s.out, (size? sizes k).isSome = true
  often : ∀ k ∈ s.out, minRuns ≤ seen runs k
  once : s.out.Nodup
  spent : s.spent = cost sizes s.out
  fits : s.spent ≤ budget

theorem step_good (runs : List (List Nat)) (sizes : Sizes) (budget minRuns : Nat) (s : State) (k : Nat)
    (g : Good runs sizes budget minRuns s) : Good runs sizes budget minRuns (step runs sizes budget minRuns s k) := by
  unfold step
  split
  · exact g
  · rename_i n hn
    split
    · exact g
    · rename_i hc
      simp only [Bool.or_eq_true, decide_eq_true_eq, not_or, Nat.not_lt, List.contains_iff_mem] at hc
      obtain ⟨⟨hnew, hoften⟩, hfit⟩ := hc
      refine ⟨?_, ?_, ?_, ?_, hfit⟩
      · intro x hx
        rcases List.mem_append.mp hx with h | h
        · exact g.inCommit x h
        · simp at h; subst h; simp [hn]
      · intro x hx
        rcases List.mem_append.mp hx with h | h
        · exact g.often x h
        · simp at h; subst h; exact hoften
      · rw [List.nodup_append]
        refine ⟨g.once, by simp, ?_⟩
        intro a ha b hb
        simp at hb
        subst hb
        exact fun e => hnew (e ▸ ha)
      · simp [cost, g.spent, hn]

theorem fold_good (runs : List (List Nat)) (sizes : Sizes) (budget minRuns : Nat) : ∀ (keys : List Nat) (s : State),
    Good runs sizes budget minRuns s → Good runs sizes budget minRuns (keys.foldl (step runs sizes budget minRuns) s)
  | [], _, g => g
  | k :: r, s, g => fold_good runs sizes budget minRuns r _ (step_good runs sizes budget minRuns s k g)

theorem prediction_is_good (runs : List (List Nat)) (sizes : Sizes) (budget minRuns : Nat) :
    Good runs sizes budget minRuns (predict runs sizes budget minRuns) :=
  fold_good _ _ _ _ _ _ ⟨by simp, by simp, List.nodup_nil, by simp [cost], Nat.zero_le _⟩

/-- Learned loading never asks for anything that is not a part of the mounted commit. -/
theorem only_parts_of_the_commit (runs : List (List Nat)) (sizes : Sizes) (budget minRuns k : Nat)
    (h : k ∈ (predict runs sizes budget minRuns).out) : (size? sizes k).isSome = true :=
  (prediction_is_good runs sizes budget minRuns).inCommit k h

theorem within_budget (runs : List (List Nat)) (sizes : Sizes) (budget minRuns : Nat) :
    cost sizes (predict runs sizes budget minRuns).out ≤ budget := by
  have g := prediction_is_good runs sizes budget minRuns
  rw [← g.spent]
  exact g.fits

theorem nothing_without_a_budget_of_parts (runs : List (List Nat)) (budget minRuns : Nat) :
    (predict runs [] budget minRuns).out = [] := by
  have g := prediction_is_good runs [] budget minRuns
  cases h : (predict runs [] budget minRuns).out with
  | nil => rfl
  | cons a r =>
    have := g.inCommit a (by rw [h]; exact List.mem_cons_self)
    simp [size?] at this

example : (predict [[1, 2, 3], [3, 1]] [(1, 4), (2, 4), (3, 4)] 8 2).out = [3, 1] := by decide
example : stillUseful 3 5 = true ∧ stillUseful 2 5 = false := by decide

end AetherVaultFormal.DriverReplay
