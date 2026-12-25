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

/-! ### Handing a whole file to the kernel -/

inductive Way | keep | new | refuse | plain
deriving DecidableEq

def way (enabled armable allowed onePiece cached : Bool) (handed plain : Nat) : Way :=
  if 0 < handed then (if armable && allowed then .keep else .refuse)
  else if enabled && armable && allowed && onePiece && cached && plain == 0 then .new else .plain

/-- The running opens of one file, by way. -/
structure Opens where
  handed : Nat
  plain : Nat

def opened (s : Opens) : Way → Opens
  | .keep | .new => { s with handed := s.handed + 1 }
  | .plain => { s with plain := s.plain + 1 }
  | .refuse => s

/-- One file is never read both ways at once. -/
def OneWay (s : Opens) : Prop := s.handed = 0 ∨ s.plain = 0

theorem one_way_at_first : OneWay ⟨0, 0⟩ := Or.inl rfl

theorem opening_keeps_one_way (e a l o c : Bool) (s : Opens) (h : OneWay s) :
    OneWay (opened s (way e a l o c s.handed s.plain)) := by
  unfold way
  split
  · rename_i held
    have none_plain : s.plain = 0 := h.resolve_left (by omega)
    split <;> simp [opened, OneWay, none_plain] <;> omega
  · rename_i held
    have none_handed : s.handed = 0 := by omega
    split
    · rename_i ok
      have : s.plain = 0 := by simp_all
      simp [opened, OneWay, this]
    · simp [opened, OneWay, none_handed]

theorem closing_keeps_one_way (s : Opens) (h : OneWay s) :
    OneWay { s with handed := s.handed - 1 } ∧ OneWay { s with plain := s.plain - 1 } := by
  unfold OneWay at *
  constructor <;> simp only <;> omega

/-- A file is handed over only when this mount may read it, it is one cached piece, and nothing reads it the other way. -/
theorem handed_only_when_allowed (e a l o c : Bool) (handed plain : Nat) (h : way e a l o c handed plain = .new) :
    e = true ∧ a = true ∧ l = true ∧ o = true ∧ c = true ∧ handed = 0 ∧ plain = 0 := by
  unfold way at h
  split at h
  · split at h <;> simp at h
  · split at h
    · simp_all <;> omega
    · simp at h

/-- A new open of a handed file is checked again. -/
theorem joining_is_checked (e a l o c : Bool) (handed plain : Nat) (h : way e a l o c handed plain = .keep) :
    a = true ∧ l = true := by
  unfold way at h
  split at h
  · split at h
    · simp_all
    · simp at h
  · split at h <;> simp at h

example : covered [(0, 4), (4, 4)] 8 2 4 = some [(0, 2, 2), (1, 0, 2)] := by decide

end AetherVaultFormal.DriverFastPath
