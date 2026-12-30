/-!
# `av_integrations.rules.health.health`: never above 100, and 90 or more means that nothing is open
-/

namespace AetherVaultFormal.MigrationStatus

def cap : Nat := 89

def percent (done total : Nat) : Nat := if total = 0 then 100 else min done total * 100 / total

def score (parts : List (Nat × Nat)) : Nat :=
  if parts = [] then 100 else (parts.map fun p => percent p.1 p.2).sum / parts.length

def health (parts : List (Nat × Nat)) (problems : Nat) : Nat :=
  if problems > 0 then min (score parts) cap else score parts

theorem percent_le (done total : Nat) : percent done total ≤ 100 := by
  unfold percent
  split
  · exact Nat.le_refl _
  · rename_i h
    refine Nat.div_le_of_le_mul ?_
    exact Nat.mul_le_mul_right 100 (Nat.min_le_right _ _)

theorem sum_le (parts : List (Nat × Nat)) : (parts.map fun p => percent p.1 p.2).sum ≤ parts.length * 100 := by
  induction parts with
  | nil => simp
  | cons p rest ih =>
    have := percent_le p.1 p.2
    simp only [List.map_cons, List.sum_cons, List.length_cons]
    omega

theorem score_le (parts : List (Nat × Nat)) : score parts ≤ 100 := by
  unfold score
  split
  · exact Nat.le_refl _
  · exact Nat.div_le_of_le_mul (sum_le parts)

theorem health_le (parts : List (Nat × Nat)) (problems : Nat) : health parts problems ≤ 100 := by
  have := score_le parts
  unfold health
  split <;> omega

/-- Ninety or more is only reached when nothing failed, was left unchecked or is open. -/
theorem ninety_means_nothing_open (parts : List (Nat × Nat)) (problems : Nat) (h : 90 ≤ health parts problems) :
    problems = 0 := by
  unfold health cap at h
  split at h <;> omega

end AetherVaultFormal.MigrationStatus
