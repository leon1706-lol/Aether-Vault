import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.mountindex`: the mapped index finds what the tree holds, and reads nothing outside itself

The children of a folder are rows next to each other whose names rise. The search returns a row only when it holds the
wanted name, and returns it whenever it is there, which is what looking through the folder would answer.
-/

namespace AetherVaultFormal.DriverMountIndex

def inside (at_ length size : Nat) : Bool := decide (at_ + length ≤ size)

def childrenInside (first count total : Nat) : Bool := count == 0 || (decide (1 < first) && decide (first + count - 1 ≤ total))

def search (get : Nat → Nat) (wanted low high : Nat) : Option Nat :=
  if _h : low < high then
    let middle := (low + high) / 2
    if get middle = wanted then some middle
    else if get middle < wanted then search get wanted (middle + 1) high
    else search get wanted low middle
  else none
termination_by high - low

theorem search_sound (get : Nat → Nat) (wanted low high i : Nat) (h : search get wanted low high = some i) :
    low ≤ i ∧ i < high ∧ get i = wanted := by
  induction low, high using search.induct get wanted with
  | case1 low high lt middle hit =>
    rw [search] at h
    simp only [lt, dite_eq_left] at h
    rw [ite_eq_left hit] at h
    obtain rfl := Option.some.inj h
    exact ⟨by omega, by omega, hit⟩
  | case2 low high lt middle miss less ih =>
    rw [search] at h
    simp only [lt, dite_eq_left] at h
    rw [ite_eq_right miss, ite_eq_left less] at h
    have := ih h
    exact ⟨by omega, this.2.1, this.2.2⟩
  | case3 low high lt middle miss more ih =>
    rw [search] at h
    simp only [lt, dite_eq_left] at h
    rw [ite_eq_right miss, ite_eq_right more] at h
    have := ih h
    exact ⟨this.1, by omega, this.2.2⟩
  | case4 low high done =>
    rw [search] at h
    simp [done] at h

/-- Names rise strictly from row to row within the range. -/
def Rising (get : Nat → Nat) (low high : Nat) : Prop := ∀ a b, low ≤ a → a < b → b < high → get a < get b

theorem search_complete (get : Nat → Nat) (wanted low high i : Nat) (up : Rising get low high) (hl : low ≤ i) (hh : i < high)
    (hit : get i = wanted) : search get wanted low high = some i := by
  induction low, high using search.induct get wanted with
  | case1 low high lt middle found =>
    have same : middle = i := by
      rcases Nat.lt_trichotomy middle i with h | h | h
      · have := up middle i (by omega) h hh
        omega
      · exact h
      · have := up i middle hl h (by omega)
        omega
    rw [search]
    simp only [lt, dite_eq_left]
    rw [ite_eq_left found]
    exact congrArg some same
  | case2 low high lt middle miss less ih =>
    have right : middle + 1 ≤ i := by
      rcases Nat.lt_or_ge middle i with h | h
      · omega
      · rcases Nat.lt_or_eq_of_le h with h | h
        · have := up i middle hl h (by omega)
          omega
        · subst h
          exact absurd hit miss
    rw [search]
    simp only [lt, dite_eq_left]
    rw [ite_eq_right miss, ite_eq_left less]
    exact ih (fun a b ha hab hb => up a b (by omega) hab hb) right hh
  | case3 low high lt middle miss more ih =>
    have left : i < middle := by
      rcases Nat.lt_trichotomy i middle with h | h | h
      · exact h
      · subst h
        exact absurd hit miss
      · have := up middle i (by omega) h hh
        omega
    rw [search]
    simp only [lt, dite_eq_left]
    rw [ite_eq_right miss, ite_eq_right more]
    exact ih (fun a b ha hab hb => up a b ha hab (by omega)) hl left
  | case4 low high done => omega

/-- A name that is in no row of the range is not found. -/
theorem absent_not_found (get : Nat → Nat) (wanted low high : Nat) (h : ∀ i, low ≤ i → i < high → get i ≠ wanted) :
    search get wanted low high = none := by
  cases found : search get wanted low high with
  | none => rfl
  | some i =>
    have := search_sound get wanted low high i found
    exact absurd this.2.2 (h i this.1 this.2.1)

theorem inside_reads_within (at_ length size k : Nat) (h : inside at_ length size = true) (hk : k < length) : at_ + k < size := by
  simp [inside] at h
  omega

theorem children_are_rows (first count total k : Nat) (h : childrenInside first count total = true) (hk : k < count) :
    1 < first + k ∧ first + k ≤ total := by
  simp [childrenInside] at h
  omega

example : search (fun i => i * 2) 6 0 10 = some 3 := by
  apply search_complete _ _ _ _ _ (fun a b _ hab _ => by omega) <;> omega

end AetherVaultFormal.DriverMountIndex
