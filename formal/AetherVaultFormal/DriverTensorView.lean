/-!
# `av_driver.rules.tensorview`: tensor ranges inside a model file

An accepted tensor list has every range inside the file, the right length for its type where the type is known, and no two
tensors sharing a byte. Reading a tensor is then an ordinary planned read of that range (`DriverReadPlan`).
-/

namespace AetherVaultFormal.DriverTensorView

structure T where
  b : Nat
  e : Nat
  n : Nat
  w : Nat

def bad (start total : Nat) (t : T) : Option Nat :=
  if !(decide (t.b ≤ t.e) && decide (start + t.e ≤ total)) then some 1
  else if t.w != 0 && t.e - t.b != t.n * t.w then some 2
  else none

def firstBad (start total : Nat) : List T → Option Nat
  | [] => none
  | t :: r => match bad start total t with
    | some c => some c
    | none => firstBad start total r

def before (x y : T) : Bool := decide (x.b < y.b) || (x.b == y.b && decide (x.e ≤ y.e))

def insert (x : T) : List T → List T
  | [] => [x]
  | y :: r => if before x y then x :: y :: r else y :: insert x r

def sort : List T → List T
  | [] => []
  | x :: r => insert x (sort r)

def separate : List T → Bool
  | a :: b :: r => decide (a.e ≤ b.b) && separate (b :: r)
  | _ => true

/-- 1: a range outside the file, 2: a length that does not fit its type, 3: two tensors share bytes. -/
def problem (start total : Nat) (ts : List T) : Option Nat :=
  if total < start then some 1
  else match firstBad start total ts with
    | some c => some c
    | none => if separate (sort ts) then none else some 3

theorem bad_none (start total : Nat) (t : T) (h : bad start total t = none) :
    t.b ≤ t.e ∧ start + t.e ≤ total ∧ (t.w ≠ 0 → t.e - t.b = t.n * t.w) := by
  unfold bad at h
  split at h
  · cases h
  · rename_i h1
    split at h
    · cases h
    · rename_i h2
      simp at h1 h2
      exact ⟨h1.1, h1.2, h2⟩

theorem firstBad_none (start total : Nat) : ∀ ts, firstBad start total ts = none → ∀ t ∈ ts, bad start total t = none
  | [], _, t, ht => by cases ht
  | x :: r, h, t, ht => by
    unfold firstBad at h
    split at h
    · cases h
    · rename_i hx
      rcases List.mem_cons.mp ht with rfl | ht
      · exact hx
      · exact firstBad_none start total r h t ht

theorem accepted_ranges_are_inside_the_file (start total : Nat) (ts : List T) (h : problem start total ts = none) :
    ∀ t ∈ ts, t.b ≤ t.e ∧ start + t.e ≤ total ∧ (t.w ≠ 0 → t.e - t.b = t.n * t.w) := by
  unfold problem at h
  split at h
  · cases h
  · split at h
    · cases h
    · rename_i hf
      exact fun t ht => bad_none start total t (firstBad_none start total ts hf t ht)

theorem mem_insert (x t : T) : ∀ l, t ∈ insert x l ↔ t = x ∨ t ∈ l
  | [] => by simp [insert]
  | y :: r => by
    unfold insert
    split
    · simp
    · simp only [List.mem_cons, mem_insert x t r]
      constructor
      · rintro (h | h | h)
        · exact Or.inr (Or.inl h)
        · exact Or.inl h
        · exact Or.inr (Or.inr h)
      · rintro (h | h | h)
        · exact Or.inr (Or.inl h)
        · exact Or.inl h
        · exact Or.inr (Or.inr h)

theorem mem_sort (t : T) : ∀ l, t ∈ sort l ↔ t ∈ l
  | [] => by simp [sort]
  | x :: r => by simp [sort, mem_insert, mem_sort t r]

theorem separate_pairwise : ∀ l : List T, separate l = true → (∀ t ∈ l, t.b ≤ t.e) → l.Pairwise (fun a b => a.e ≤ b.b)
  | [], _, _ => List.Pairwise.nil
  | [a], _, _ => by simp
  | a :: b :: r, h, hv => by
    simp only [separate, Bool.and_eq_true, decide_eq_true_eq] at h
    have ih := separate_pairwise (b :: r) h.2 (fun t ht => hv t (List.mem_cons_of_mem _ ht))
    refine List.Pairwise.cons (fun c hc => ?_) ih
    rcases List.mem_cons.mp hc with rfl | hc
    · exact h.1
    · have hb := hv b (List.mem_cons_of_mem _ (List.mem_cons_self))
      have := (List.pairwise_cons.mp ih).1 c hc
      omega

/-- No two accepted tensors share a byte: in file order, each ends before every later one begins. -/
theorem accepted_tensors_do_not_overlap (start total : Nat) (ts : List T) (h : problem start total ts = none) :
    (sort ts).Pairwise (fun a b => a.e ≤ b.b) := by
  have inside := accepted_ranges_are_inside_the_file start total ts h
  unfold problem at h
  split at h
  · cases h
  · split at h
    · cases h
    · split at h
      · rename_i hs
        exact separate_pairwise _ hs (fun t ht => (inside t ((mem_sort t ts).mp ht)).1)
      · cases h

example : problem 8 24 [⟨8, 16, 2, 4⟩, ⟨0, 8, 2, 4⟩] = none := by decide
example : problem 8 24 [⟨0, 8, 2, 4⟩, ⟨4, 12, 2, 4⟩] = some 3 := by decide
example : problem 8 24 [⟨0, 32, 8, 4⟩] = some 1 := by decide
example : problem 8 24 [⟨0, 8, 3, 4⟩] = some 2 := by decide

end AetherVaultFormal.DriverTensorView
