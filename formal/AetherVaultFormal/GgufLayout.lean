/-!
# `av_driver.rules.gguflayout`: a GGUF file cut into pieces

A header piece and one piece per tensor, from each tensor's start to the next one's, so alignment padding is never left out.
Accepted layouts cover the file exactly and have no empty or overlapping piece; anything else is refused.
-/

namespace AetherVaultFormal.GgufLayout

def insert (x : Nat) : List Nat → List Nat
  | [] => [x]
  | y :: r => if x ≤ y then x :: y :: r else y :: insert x r

def sort : List Nat → List Nat
  | [] => []
  | x :: r => insert x (sort r)

def increasing : List Nat → Bool
  | a :: b :: r => decide (a < b) && increasing (b :: r)
  | _ => true

def gaps : List Nat → List Nat
  | a :: b :: r => (b - a) :: gaps (b :: r)
  | _ => []

def powerOfTwo (a : Nat) : Bool := a != 0 && (a &&& (a - 1)) == 0

def dataStart (headerEnd alignment : Nat) : Nat := (headerEnd + alignment - 1) / alignment * alignment

def bounds (headerEnd alignment total : Nat) (offsets : List Nat) : List Nat :=
  0 :: ((sort offsets).map (dataStart headerEnd alignment + ·) ++ [total])

def pieceSizes (headerEnd alignment total : Nat) (offsets : List Nat) : Option (List Nat) :=
  if powerOfTwo alignment && !offsets.isEmpty && offsets.all (fun o => o % alignment == 0)
      && increasing (bounds headerEnd alignment total offsets) then
    some (gaps (bounds headerEnd alignment total offsets))
  else none

/-- Along an increasing list, the gaps add up to the distance from the first to the last bound. -/
theorem sum_gaps : ∀ (l : List Nat) (a : Nat), increasing (a :: l) = true → a + (gaps (a :: l)).sum = (a :: l).getLast (by simp) := by
  intro l
  induction l with
  | nil => intro a _; simp [gaps]
  | cons b r ih =>
    intro a h
    simp only [increasing, Bool.and_eq_true, decide_eq_true_eq] at h
    have := ih b h.2
    simp only [gaps, List.sum_cons]
    rw [List.getLast_cons (by simp)]
    omega

theorem no_empty_piece : ∀ (l : List Nat), increasing l = true → ∀ s ∈ gaps l, 0 < s
  | [], _, s, hs => by simp [gaps] at hs
  | [_], _, s, hs => by simp [gaps] at hs
  | a :: b :: r, h, s, hs => by
    simp only [increasing, Bool.and_eq_true, decide_eq_true_eq] at h
    simp only [gaps, List.mem_cons] at hs
    rcases hs with rfl | hs
    · omega
    · exact no_empty_piece (b :: r) h.2 s hs

theorem accepted_covers_the_file (h a total : Nat) (offs sizes : List Nat) (hs : pieceSizes h a total offs = some sizes) :
    sizes.sum = total := by
  unfold pieceSizes at hs
  split at hs
  · rename_i hc
    simp only [Bool.and_eq_true] at hc
    injection hs with hs
    subst hs
    have := sum_gaps ((sort offs).map (dataStart h a + ·) ++ [total]) 0 hc.2
    simp only [bounds]
    rw [List.getLast_cons (by simp)] at this
    simp at this
    omega
  · cases hs

theorem accepted_has_no_empty_piece (h a total : Nat) (offs sizes : List Nat) (hs : pieceSizes h a total offs = some sizes) :
    ∀ s ∈ sizes, 0 < s := by
  unfold pieceSizes at hs
  split at hs
  · rename_i hc
    simp only [Bool.and_eq_true] at hc
    injection hs with hs
    subst hs
    exact no_empty_piece _ hc.2
  · cases hs

theorem no_tensors_is_refused (h a total : Nat) : pieceSizes h a total [] = none := by simp [pieceSizes]
theorem zero_alignment_is_refused (h total : Nat) (offs : List Nat) : pieceSizes h 0 total offs = none := by
  simp [pieceSizes, powerOfTwo]

example : pieceSizes 40 32 200 [64, 0] = some [64, 64, 72] := by decide
example : pieceSizes 40 32 200 [0, 0] = none := by decide
example : pieceSizes 40 32 200 [0, 160] = none := by decide
example : pieceSizes 40 3 200 [0] = none := by decide

end AetherVaultFormal.GgufLayout
