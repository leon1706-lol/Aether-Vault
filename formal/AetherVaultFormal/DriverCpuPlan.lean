/-!
# `av_driver.rules.cpuplan`: worker counts and processor choice

Every count is at least one and within the processors, the quota and the user's limit; the processors chosen for a transfer are
always a part of the allowed ones.
-/

namespace AetherVaultFormal.DriverCpuPlan

def base0 (allowed quota limit : Nat) : Nat := max 1 (min (if quota == 0 then allowed else min allowed quota) limit)

def base (allowed quota limit : Nat) (slow : Bool) : Nat :=
  if slow then max 1 (base0 allowed quota limit / 2) else base0 allowed quota limit

def workers (allowed quota limit : Nat) (busy low : Bool) : Nat × Nat × Nat :=
  let b := base allowed quota limit (busy || low)
  (b, max 1 (b / 2), min b 4)

def keep (allowed g : List Nat) : List Nat := g.filter (fun c => allowed.contains c)

def numbered : Nat → List (List Nat) → List (Nat × List Nat)
  | _, [] => []
  | i, g :: r => (i, g) :: numbered (i + 1) r

/-- The first of the longest lists. -/
def longest : List (List Nat) → List Nat
  | [] => []
  | g :: r => if (longest r).length ≤ g.length then g else longest r

def usable (groups : List (List Nat)) (allowed : List Nat) : List (Nat × List Nat) :=
  ((numbered 0 groups).map (fun p => (p.1, keep allowed p.2))).filter (fun p => !p.2.isEmpty)

def candidates (groups : List (List Nat)) (big : Option Nat) (allowed : List Nat) (userOnBig : Bool) : List (List Nat) :=
  let u := usable groups allowed
  let u := if userOnBig && decide (u.length > 1) then u.filter (fun p => some p.1 != big) else u
  u.map (·.2)

def affinity (groups : List (List Nat)) (big : Option Nat) (allowed : List Nat) (userOnBig : Bool) : List Nat :=
  match candidates groups big allowed userOnBig with
  | [] => allowed
  | g :: r => longest (g :: r)

def classed (cpus efficiency : List Nat) (background : Bool) : List Nat :=
  if (cpus.filter (fun c => efficiency.contains c == background)).isEmpty then cpus
  else cpus.filter (fun c => efficiency.contains c == background)

theorem classed_is_part (cpus efficiency : List Nat) (b : Bool) : ∀ c ∈ classed cpus efficiency b, c ∈ cpus := by
  intro c hc
  unfold classed at hc
  split at hc
  · exact hc
  · exact (List.mem_filter.mp hc).1

theorem classed_never_leaves_nothing (cpus efficiency : List Nat) (b : Bool) (h : cpus ≠ []) : classed cpus efficiency b ≠ [] := by
  unfold classed
  split
  · exact h
  · rename_i he
    intro hn
    rw [hn] at he
    exact he rfl

theorem base0_pos (a q l : Nat) : 1 ≤ base0 a q l := by unfold base0; omega

theorem base_pos (a q l : Nat) (s : Bool) : 1 ≤ base a q l s := by
  unfold base; have := base0_pos a q l; split <;> omega

theorem base_within (a q l : Nat) (s : Bool) (ha : 1 ≤ a) (hl : 1 ≤ l) :
    base a q l s ≤ a ∧ base a q l s ≤ l ∧ (0 < q → base a q l s ≤ q) := by
  have h : base0 a q l ≤ a ∧ base0 a q l ≤ l ∧ (0 < q → base0 a q l ≤ q) := by
    unfold base0
    by_cases hq : q = 0
    · subst hq; simp; omega
    · simp [hq]; omega
  unfold base; split <;> omega

theorem every_count_is_at_least_one (a q l : Nat) (b m : Bool) :
    1 ≤ (workers a q l b m).1 ∧ 1 ≤ (workers a q l b m).2.1 ∧ 1 ≤ (workers a q l b m).2.2 := by
  have := base_pos a q l (b || m)
  simp only [workers]; omega

theorem longest_mem : ∀ l : List (List Nat), l ≠ [] → longest l ∈ l
  | [], h => absurd rfl h
  | g :: r, _ => by
    unfold longest
    split
    · exact List.mem_cons_self
    · rename_i hlt
      have hr : r ≠ [] := by
        intro h; subst h; simp [longest] at hlt
      exact List.mem_cons_of_mem _ (longest_mem r hr)

theorem candidate_is_allowed (groups : List (List Nat)) (big : Option Nat) (allowed : List Nat) (u : Bool) (g : List Nat)
    (hg : g ∈ candidates groups big allowed u) : ∀ c ∈ g, c ∈ allowed := by
  unfold candidates at hg
  simp only [List.mem_map] at hg
  obtain ⟨p, hp, rfl⟩ := hg
  have hp' : p ∈ usable groups allowed := by
    split at hp
    · exact (List.mem_filter.mp hp).1
    · exact hp
  unfold usable at hp'
  obtain ⟨hp', _⟩ := List.mem_filter.mp hp'
  obtain ⟨q, _, rfl⟩ := List.mem_map.mp hp'
  intro c hc
  have := (List.mem_filter.mp hc).2
  simpa using this

theorem affinity_is_allowed (groups : List (List Nat)) (big : Option Nat) (allowed : List Nat) (u : Bool) :
    ∀ c ∈ affinity groups big allowed u, c ∈ allowed := by
  intro c hc
  unfold affinity at hc
  split at hc
  · exact hc
  · rename_i g r h
    have hm := longest_mem (g :: r) (by simp)
    rw [← h] at hm hc
    exact candidate_is_allowed groups big allowed u _ hm c hc

example : affinity [[0, 1, 2], [3, 4, 5]] (some 0) [0, 1, 2, 3, 4, 5] true = [3, 4, 5] := by decide
example : affinity [[0, 1, 2], [3]] (some 0) [0, 1, 2, 3] false = [0, 1, 2] := by decide
example : affinity [] none [0, 1] false = [0, 1] := by decide
example : workers 16 0 8 true false = (4, 2, 4) := by decide

end AetherVaultFormal.DriverCpuPlan
