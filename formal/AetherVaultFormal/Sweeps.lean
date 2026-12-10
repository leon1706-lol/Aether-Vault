import Mathlib.Data.List.Basic
import Mathlib.Order.MinMax
import Mathlib.Order.Basic

/-!
# `sweeps._slug` and `best_trial`

`slug` collapses every run of non-alphanumerics to one `-` and trims the ends (case folding is a separate `str.lower`).
`best` is the optimum of the finite scores of the completed trials.
-/

namespace AetherVaultFormal.Sweeps

def isAl (c : Char) : Bool := ('a' ≤ c && c ≤ 'z') || ('A' ≤ c && c ≤ 'Z') || ('0' ≤ c && c ≤ '9')

def go (prevDash : Bool) : List Char → List Char
  | [] => []
  | c :: cs => if isAl c then c :: go false cs else if prevDash then go true cs else '-' :: go true cs

def trimDash (l : List Char) : List Char :=
  (l.dropWhile (· == '-')).reverse.dropWhile (· == '-') |>.reverse

def sweepName : List Char := ['s', 'w', 'e', 'e', 'p']

def slugCore (l : List Char) : List Char := trimDash (go false l)

def slug (l : List Char) : List Char := if (slugCore l).isEmpty then sweepName else slugCore l

theorem mem_dw (p : Char → Bool) (l : List Char) : ∀ c ∈ l.dropWhile p, c ∈ l := by
  induction l with
  | nil => simp
  | cons x xs ih =>
    intro c hc
    by_cases hp : p x = true
    · rw [List.dropWhile_cons_of_pos hp] at hc
      exact List.mem_cons_of_mem _ (ih c hc)
    · rw [List.dropWhile_cons_of_neg (by simpa using hp)] at hc
      exact hc

theorem go_charset (p : Bool) (l : List Char) : ∀ c ∈ go p l, isAl c = true ∨ c = '-' := by
  induction l generalizing p with
  | nil => simp [go]
  | cons x xs ih =>
    intro c hc
    unfold go at hc
    split_ifs at hc with h1 h2
    · rcases List.mem_cons.mp hc with rfl | hc
      · exact Or.inl h1
      · exact ih false c hc
    · exact ih true c hc
    · rcases List.mem_cons.mp hc with rfl | hc
      · exact Or.inr rfl
      · exact ih true c hc

theorem trim_subset (l : List Char) : ∀ c ∈ trimDash l, c ∈ l := by
  intro c hc
  unfold trimDash at hc
  have h1 := mem_dw _ _ c (List.mem_reverse.mp hc)
  exact mem_dw _ _ c (List.mem_reverse.mp h1) |> fun h => by simpa using h

/-- `slug_charset`: only alphanumerics and `-` survive. -/
theorem slug_charset (l : List Char) : ∀ c ∈ slug l, isAl c = true ∨ c = '-' := by
  intro c hc
  unfold slug at hc
  split_ifs at hc with h
  · simp only [sweepName] at hc
    simp [isAl] at hc ⊢
    rcases hc with rfl | rfl | rfl | rfl | rfl <;> simp
  · exact go_charset false l c (trim_subset _ c hc)

theorem slug_nonempty (l : List Char) : slug l ≠ [] := by
  unfold slug
  split_ifs with h
  · simp [sweepName]
  · simpa using h

/-- Optimum of a score list. -/
def bestMin : List Int → Option Int
  | [] => none
  | x :: xs => some (match bestMin xs with | none => x | some y => min x y)

def bestMax : List Int → Option Int
  | [] => none
  | x :: xs => some (match bestMax xs with | none => x | some y => max x y)

theorem bestMin_mem (l : List Int) (b : Int) (h : bestMin l = some b) : b ∈ l := by
  induction l generalizing b with
  | nil => simp [bestMin] at h
  | cons x xs ih =>
    simp only [bestMin, Option.some.injEq] at h
    cases hb : bestMin xs with
    | none => simp [hb] at h; simp [← h]
    | some y =>
      simp only [hb] at h
      have hy := ih y hb
      rcases min_choice x y with e | e <;> rw [e] at h <;> simp [← h, hy]

theorem bestMin_optimal (l : List Int) (b : Int) (h : bestMin l = some b) : ∀ z ∈ l, b ≤ z := by
  induction l generalizing b with
  | nil => simp
  | cons x xs ih =>
    simp only [bestMin, Option.some.injEq] at h
    intro z hz
    cases hb : bestMin xs with
    | none =>
      simp only [hb] at h
      have : xs = [] := by
        cases xs with
        | nil => rfl
        | cons a as => simp [bestMin] at hb
      subst this; simp at hz; omega
    | some y =>
      simp only [hb] at h
      rcases List.mem_cons.mp hz with rfl | hz
      · rw [← h]; exact min_le_left _ _
      · have := ih y hb z hz
        rw [← h]; exact le_trans (min_le_right _ _) this

theorem bestMax_mem (l : List Int) (b : Int) (h : bestMax l = some b) : b ∈ l := by
  induction l generalizing b with
  | nil => simp [bestMax] at h
  | cons x xs ih =>
    simp only [bestMax, Option.some.injEq] at h
    cases hb : bestMax xs with
    | none => simp [hb] at h; simp [← h]
    | some y =>
      simp only [hb] at h
      have hy := ih y hb
      rcases max_choice x y with e | e <;> rw [e] at h <;> simp [← h, hy]

theorem bestMax_optimal (l : List Int) (b : Int) (h : bestMax l = some b) : ∀ z ∈ l, z ≤ b := by
  induction l generalizing b with
  | nil => simp
  | cons x xs ih =>
    simp only [bestMax, Option.some.injEq] at h
    intro z hz
    cases hb : bestMax xs with
    | none =>
      simp only [hb] at h
      have : xs = [] := by
        cases xs with
        | nil => rfl
        | cons a as => simp [bestMax] at hb
      subst this; simp at hz; omega
    | some y =>
      simp only [hb] at h
      rcases List.mem_cons.mp hz with rfl | hz
      · rw [← h]; exact le_max_left _ _
      · have := ih y hb z hz
        rw [← h]; exact le_trans this (le_max_right _ _)

theorem no_scores_no_best : bestMin [] = none := rfl

end AetherVaultFormal.Sweeps
