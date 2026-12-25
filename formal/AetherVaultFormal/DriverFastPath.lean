/-!
# `av_driver.rules.fastpath`: the compiled read path returns the bytes of the file, or nothing
-/

namespace AetherVaultFormal.DriverFastPath

def mayArm (writable strict verifyAlways safeMode plainFile active : Bool) : Bool :=
  plainFile && active && !(writable || strict || verifyAlways || safeMode)

/-- An arming lasts two seconds; ages are in milliseconds here. -/
def expired (age : Nat) : Bool := 2000 ≤ age

/-- The walk over the armed pieces `(start, length)`: `(piece, position in it, bytes)` for each part of the read. -/
def steps : List (Nat × Nat) → Nat → Nat → Nat → Option (List (Nat × Nat × Nat))
  | [], _, offset, stop => if stop ≤ offset then some [] else none
  | (start, count) :: rest, index, offset, stop =>
    if stop ≤ offset then some []
    else if offset < start then none
    else if offset < start + count then
      (steps rest (index + 1) (offset + (min stop (start + count) - offset)) stop).map
        ((index, offset - start, min stop (start + count) - offset) :: ·)
    else steps rest (index + 1) offset stop

def covered (pieces : List (Nat × Nat)) (size offset length : Nat) : Option (List (Nat × Nat × Nat)) :=
  if size ≤ offset then some [] else steps pieces 0 offset (offset + min length (size - offset))

/-- The same walk over the bytes: each armed piece is a copy of its part of the file. -/
def joined (content : List UInt8) : List (Nat × Nat) → Nat → Nat → Option (List UInt8)
  | [], offset, stop => if stop ≤ offset then some [] else none
  | (start, count) :: rest, offset, stop =>
    if stop ≤ offset then some []
    else if offset < start then none
    else if offset < start + count then
      (joined content rest (offset + (min stop (start + count) - offset)) stop).map
        ((((content.drop start).take count).drop (offset - start)).take (min stop (start + count) - offset) ++ ·)
    else joined content rest offset stop

/-- Whatever is served is exactly the bytes of the file at that place. -/
theorem served_is_the_file (content : List UInt8) (pieces : List (Nat × Nat)) (offset stop : Nat) (out : List UInt8)
    (h : joined content pieces offset stop = some out) : out = (content.drop offset).take (stop - offset) := by
  induction pieces generalizing offset out with
  | nil =>
    unfold joined at h
    split at h
    · have empty : stop - offset = 0 := by omega
      simp_all
    · simp at h
  | cons piece rest ih =>
    obtain ⟨start, count⟩ := piece
    unfold joined at h
    split at h
    · have empty : stop - offset = 0 := by omega
      simp_all
    · split at h
      · simp at h
      · split at h
        · rw [Option.map_eq_some_iff] at h
          obtain ⟨tail, found, joinedUp⟩ := h
          have later := ih _ _ found
          have part : (((content.drop start).take count).drop (offset - start)).take (min stop (start + count) - offset)
              = (content.drop offset).take (min stop (start + count) - offset) := by
            rw [List.drop_take, List.drop_drop, List.take_take]
            congr 1
            · omega
            · congr 1
              omega
          rw [← joinedUp, part, later, ← List.drop_drop]
          have total : stop - offset = (min stop (start + count) - offset)
              + (stop - (offset + (min stop (start + count) - offset))) := by omega
          conv => rhs; rw [total, List.take_add]
        · exact ih _ _ h

/-- The walk over positions and the walk over bytes answer for the same reads. -/
theorem same_reads_covered (content : List UInt8) (pieces : List (Nat × Nat)) (index offset stop : Nat) :
    (joined content pieces offset stop).isSome = (steps pieces index offset stop).isSome := by
  induction pieces generalizing index offset with
  | nil => unfold joined steps; split <;> rfl
  | cons piece rest ih =>
    obtain ⟨start, count⟩ := piece
    unfold joined steps
    split
    · rfl
    · split
      · rfl
      · split
        · simp [ih (index + 1)]
        · exact ih _ _

/-- With nothing armed, no byte is served. -/
theorem nothing_armed_nothing_served (size offset length : Nat) (inside : offset < size) (some_bytes : 0 < length) :
    covered [] size offset length = none := by
  unfold covered steps
  rw [if_neg (by omega), if_neg (by omega)]

theorem armed_only_plain_read_only (w s v m p a : Bool) (h : mayArm w s v m p a = true) :
    w = false ∧ s = false ∧ v = false ∧ m = false ∧ p = true ∧ a = true := by
  cases w <;> cases s <;> cases v <;> cases m <;> cases p <;> cases a <;> simp_all [mayArm]

theorem expiry_stays (age later : Nat) (h : expired age = true) (after : age ≤ later) : expired later = true := by
  simp only [expired, decide_eq_true_eq] at h ⊢
  omega

example : covered [(0, 4), (4, 4)] 8 2 4 = some [(0, 2, 2), (1, 0, 2)] := by decide

end AetherVaultFormal.DriverFastPath
