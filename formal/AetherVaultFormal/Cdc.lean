import Mathlib.Data.List.Basic

/-!
# C++ `CdcCutter` (src/core.cpp): the content-defined-chunking cut decision

Positions and sizes are `Nat` (a file is far below 2^64 bytes); the rolling hash is a wrapping `UInt64`. The gear
table is splitmix64 from a fixed seed, as in the C++.
-/

namespace AetherVaultFormal.Cdc

def gamma : UInt64 := 0x9E3779B97F4A7C15

def mix (state : UInt64) : UInt64 :=
  let z := (state ^^^ (state >>> 30)) * 0xBF58476D1CE4E5B9
  let z := (z ^^^ (z >>> 27)) * 0x94D049BB133111EB
  z ^^^ (z >>> 31)

/-- 256 gear values, in table order (the C++ state starts at gamma and adds gamma before the first entry). -/
def gearList : List UInt64 := (List.range 256).map fun i => mix (gamma * (i + 2).toUInt64)

def gear (b : Nat) : UInt64 := gearList.getD b 0

structure St where
  mask : UInt64
  min : Nat
  max : Nat
  fsize : Nat
  lastValid : Nat
  hash : UInt64 := 0
  chunkStart : Nat := 0
  pos : Nat := 0

def pow2Floor (avg : Nat) : Nat := Nat.pow 2 (Nat.log2 avg)

def init (min avg max fsize : Nat) : St :=
  { mask := (pow2Floor avg - 1).toUInt64, min := min, max := max, fsize := fsize,
    lastValid := if min < fsize then fsize - min else 0 }

def nextHash (s : St) (b : Nat) : UInt64 := (s.hash <<< 1) + gear b

def sizeSoFar (s : St) : Nat := s.pos + 1 - s.chunkStart

def cutCond (s : St) (b : Nat) : Bool :=
  let size := sizeSoFar s
  let boundary := ((nextHash s b &&& s.mask) == 0) && decide (s.min ≤ size) && decide (size < s.max)
  let overflow := decide (s.max ≤ size)
  let lastChance := decide (s.pos + 1 = s.lastValid) && decide (s.min ≤ size) && decide (s.max < size + s.min)
  (boundary || overflow || lastChance) && decide (s.min ≤ s.fsize - (s.pos + 1)) && decide (s.pos + 1 < s.fsize)

def feed (s : St) (b : Nat) : St × Bool :=
  if cutCond s b then ({ s with hash := 0, chunkStart := s.pos + 1, pos := s.pos + 1 }, true)
  else ({ s with hash := nextHash s b, pos := s.pos + 1 }, false)

/-- Cut offsets (the next chunk's first byte) for a byte sequence. -/
def cuts (s : St) : List Nat → List Nat
  | [] => []
  | b :: bs =>
    let r := feed s b
    if r.2 then r.1.pos :: cuts r.1 bs else cuts r.1 bs

/-- Chunk sizes from cut offsets and the file size. -/
def sizes (cs : List Nat) (total : Nat) : List Nat :=
  (List.zipWith (· - ·) (cs ++ [total]) (0 :: cs))

theorem cut_inside_file (s : St) (b : Nat) (h : cutCond s b = true) : s.pos + 1 < s.fsize := by
  unfold cutCond at h
  simp only [Bool.and_eq_true, decide_eq_true_eq] at h
  exact h.2

theorem cut_leaves_min_room (s : St) (b : Nat) (h : cutCond s b = true) : s.min ≤ s.fsize - (s.pos + 1) := by
  unfold cutCond at h
  simp only [Bool.and_eq_true, decide_eq_true_eq] at h
  exact h.1.2

/-- A cut chunk is at least `min` bytes (given `min ≤ max`). -/
theorem cut_chunk_ge_min (s : St) (b : Nat) (hm : s.min ≤ s.max) (h : cutCond s b = true) : s.min ≤ sizeSoFar s := by
  unfold cutCond at h
  simp only [Bool.and_eq_true, Bool.or_eq_true, decide_eq_true_eq] at h
  obtain ⟨⟨(hb | ho) | hl, _⟩, _⟩ := h
  · exact hb.1.2
  · have : s.max ≤ sizeSoFar s := ho
    omega
  · exact hl.1.2

theorem feed_cut_resets (s : St) (b : Nat) (h : cutCond s b = true) :
    (feed s b).1.hash = 0 ∧ (feed s b).1.chunkStart = s.pos + 1 := by
  simp [feed, h]

theorem feed_advances (s : St) (b : Nat) : (feed s b).1.pos = s.pos + 1 := by
  unfold feed; split_ifs <;> rfl

end AetherVaultFormal.Cdc
