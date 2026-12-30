import Mathlib.Data.Multiset.Sort
import Mathlib.Data.String.Basic

/-!
# `av_integrations.rules.manifest.root`: one root per set of rows, whatever their order, and another for other rows
-/


namespace AetherVaultFormal.MigrationManifest

variable (join : String → String → String)

/-- One level up: neighbours are joined, an odd last one goes up unchanged. -/
def pairs : List String → List String
  | a :: b :: rest => join a b :: pairs rest
  | l => l

def climb : Nat → List String → List String
  | 0, l => l
  | n + 1, l => if l.length ≤ 1 then l else climb n (pairs join l)

def top (empty : String) (sorted : List String) : String :=
  (climb join sorted.length sorted).headD empty

def root (empty : String) (leaves : List String) : String :=
  top join empty (Multiset.sort (↑leaves : Multiset String) (· ≤ ·))

theorem order_free (empty : String) (l1 l2 : List String) (h : l1.Perm l2) : root join empty l1 = root join empty l2 := by
  unfold root
  rw [Multiset.coe_eq_coe.mpr h]

theorem pairs_length : ∀ l : List String, (pairs join l).length = (l.length + 1) / 2
  | [] => by simp [pairs]
  | [_] => by simp [pairs]
  | _ :: _ :: rest => by
    simp only [pairs, List.length_cons, pairs_length rest]
    omega

theorem pairs_injective (hj : ∀ a b c d, join a b = join c d → a = c ∧ b = d) :
    ∀ l1 l2 : List String, l1.length = l2.length → pairs join l1 = pairs join l2 → l1 = l2
  | [], [], _, _ => rfl
  | [_], [_], _, h => by simpa [pairs] using h
  | a :: b :: r, c :: d :: s, hl, h => by
    simp only [pairs, List.cons.injEq] at h
    obtain ⟨hhead, htail⟩ := h
    obtain ⟨rfl, rfl⟩ := hj _ _ _ _ hhead
    rw [pairs_injective hj r s (by simpa using hl) htail]
  | [], _ :: _, hl, _ => by simp at hl
  | _ :: _, [], hl, _ => by simp at hl
  | [_], _ :: _ :: _, hl, _ => by simp at hl
  | _ :: _ :: _, [_], hl, _ => by simp at hl

theorem climb_length (n : Nat) (l1 l2 : List String) (h : l1.length = l2.length) :
    (climb join n l1).length = (climb join n l2).length := by
  induction n generalizing l1 l2 with
  | zero => exact h
  | succ n ih =>
    simp only [climb, h]
    split
    · exact h
    · exact ih _ _ (by rw [pairs_length, pairs_length, h])

theorem climb_short (n : Nat) (l : List String) (h : l.length ≤ n + 1) : (climb join n l).length ≤ 1 := by
  induction n generalizing l with
  | zero => simpa [climb] using h
  | succ n ih =>
    simp only [climb]
    split
    · assumption
    · exact ih _ (by rw [pairs_length]; omega)

theorem climb_injective (hj : ∀ a b c d, join a b = join c d → a = c ∧ b = d) (n : Nat) (l1 l2 : List String)
    (hl : l1.length = l2.length) (h : climb join n l1 = climb join n l2) : l1 = l2 := by
  induction n generalizing l1 l2 with
  | zero => exact h
  | succ n ih =>
    simp only [climb, ← hl] at h
    split at h
    · exact h
    · exact pairs_injective join hj _ _ hl (ih _ _ (by rw [pairs_length, pairs_length, hl]) h)

/-- With a `join` that cannot collide, equally many rows with the same root are the same rows. -/
theorem changed_row_changes_root (hj : ∀ a b c d, join a b = join c d → a = c ∧ b = d) (empty : String)
    (l1 l2 : List String) (hl : l1.length = l2.length) (h : root join empty l1 = root join empty l2) : l1.Perm l2 := by
  unfold root top at h
  have hs : (Multiset.sort (↑l1 : Multiset String) (· ≤ ·)).length
      = (Multiset.sort (↑l2 : Multiset String) (· ≤ ·)).length := by simp [hl]
  have hsorted : Multiset.sort (↑l1 : Multiset String) (· ≤ ·) = Multiset.sort (↑l2 : Multiset String) (· ≤ ·) := by
    apply climb_injective join hj (Multiset.sort (↑l1 : Multiset String) (· ≤ ·)).length _ _ hs
    rw [← hs] at h
    have hlen := climb_length join (Multiset.sort (↑l1 : Multiset String) (· ≤ ·)).length _ _ hs
    have hshort := climb_short join (Multiset.sort (↑l1 : Multiset String) (· ≤ ·)).length
      (Multiset.sort (↑l1 : Multiset String) (· ≤ ·)) (by omega)
    revert h hlen hshort
    generalize climb join _ (Multiset.sort (↑l1 : Multiset String) (· ≤ ·)) = x
    generalize climb join _ (Multiset.sort (↑l2 : Multiset String) (· ≤ ·)) = y
    intro h hlen hshort
    match x, y with
    | [], [] => rfl
    | [_], [_] => simpa using h
    | [], _ :: _ => simp at hlen
    | _ :: _, [] => simp at hlen
    | _ :: _ :: _, _ => simp at hshort
    | [_], _ :: _ :: _ => simp at hlen
  have : (↑l1 : Multiset String) = ↑l2 := by
    rw [← Multiset.sort_eq (↑l1 : Multiset String) (· ≤ ·), ← Multiset.sort_eq (↑l2 : Multiset String) (· ≤ ·), hsorted]
  exact Multiset.coe_eq_coe.mp this

end AetherVaultFormal.MigrationManifest
