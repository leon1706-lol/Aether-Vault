/-!
# `av_driver.rules.lazyblocks`: a lazily copied file reads exactly like a fully copied one
-/

namespace AetherVaultFormal.DriverLazyBlocks

/-- What byte `i` of the upper file reads as: from the base only while its block is missing and `i` is below the limit. -/
def view {α} (block limit : Nat) (present : Nat → Bool) (base file : Nat → α) (i : Nat) : α :=
  if !present (i / block) && i < limit then base i else file i

def isTouched (offset length block b : Nat) : Bool :=
  decide (0 < length) && decide (offset / block ≤ b) && decide (b ≤ (offset + length - 1) / block)

def fills (offset length block limit : Nat) (present : Nat → Bool) (b : Nat) : Bool :=
  isTouched offset length block b && !present b && decide (b * block < limit) &&
    !(decide (offset ≤ b * block) && decide (min ((b + 1) * block) limit ≤ offset + length))

/-- The upper file after a write: fill from the base first, then put the new bytes. -/
def written {α} (offset length block limit : Nat) (present : Nat → Bool) (base file data : Nat → α) (i : Nat) : α :=
  if offset ≤ i && i < offset + length then data i
  else if fills offset length block limit present (i / block) && i < limit then base i else file i

def presentAfter (offset length block : Nat) (present : Nat → Bool) (b : Nat) : Bool :=
  present b || isTouched offset length block b

theorem in_range_touched (offset length block i : Nat) (h₁ : offset ≤ i) (h₂ : i < offset + length) :
    isTouched offset length block (i / block) = true := by
  have a : offset / block ≤ i / block := Nat.div_le_div_right h₁
  have b : i / block ≤ (offset + length - 1) / block := Nat.div_le_div_right (by omega)
  have c : 0 < length := by omega
  simp [isTouched, a, b, c]

/-- A write changes exactly the written bytes of what the file reads as. -/
theorem write_reads_back {α} (offset length block limit : Nat) (present : Nat → Bool) (base file data : Nat → α)
    (positive : 0 < block) (i : Nat) :
    view block limit (presentAfter offset length block present) base
        (written offset length block limit present base file data) i =
      if offset ≤ i && i < offset + length then data i else view block limit present base file i := by
  have low : i / block * block ≤ i := Nat.div_mul_le_self i block
  have high : i < (i / block + 1) * block := by
    rw [Nat.mul_comm]; exact Nat.lt_mul_div_succ i positive
  by_cases inside : offset ≤ i ∧ i < offset + length
  · have t := in_range_touched offset length block i inside.1 inside.2
    simp [view, presentAfter, written, t, inside.1, inside.2]
  · have out : (decide (offset ≤ i) && decide (i < offset + length)) = false := by
      simp only [Bool.and_eq_false_iff, decide_eq_false_iff_not]
      omega
    by_cases t : isTouched offset length block (i / block) = true
    · by_cases p : present (i / block) = true
      · simp [view, presentAfter, written, fills, out, t, p]
      · have p' : present (i / block) = false := by simpa using p
        by_cases below : i < limit
        · have start : i / block * block < limit := by omega
          have partly : (decide (offset ≤ i / block * block) &&
              decide (min ((i / block + 1) * block) limit ≤ offset + length)) = false := by
            simp only [Bool.and_eq_false_iff, decide_eq_false_iff_not]
            omega
          have f : fills offset length block limit present (i / block) = true := by
            simp only [fills, t, p', partly]
            simp [start]
          simp [view, presentAfter, written, out, t, p', f, below]
        · simp [view, presentAfter, written, out, t, p', below]
    · have t' : isTouched offset length block (i / block) = false := by simpa using t
      simp [view, presentAfter, written, fills, out, t']

/-- Cutting the file keeps every byte below the new size. -/
theorem shorten_keeps {α} (block limit size : Nat) (present : Nat → Bool) (base file : Nat → α) (i : Nat) (h : i < size) :
    view block (min limit size) present base file i = view block limit present base file i := by
  have : (decide (i < min limit size)) = decide (i < limit) := by
    apply decide_eq_decide.mpr; omega
  simp [view, this]

/-- What was cut off never reads as base content again, however far the file grows afterwards. -/
theorem cut_never_returns {α} (block limit size : Nat) (present : Nat → Bool) (base file : Nat → α) (i : Nat)
    (h : size ≤ i) : view block (min limit size) present base file i = file i := by
  have : ¬ i < min limit size := by omega
  simp [view, this]

/-- Filling every missing block turns the view into a plain file with the same content. -/
theorem complete_same {α} (block limit : Nat) (present : Nat → Bool) (base file : Nat → α) (i : Nat) :
    view block limit (fun _ => true) base (view block limit present base file) i = view block limit present base file i := by
  simp [view]

example : fills 1 1 4 10 (fun _ => false) 0 = true := by decide

end AetherVaultFormal.DriverLazyBlocks
