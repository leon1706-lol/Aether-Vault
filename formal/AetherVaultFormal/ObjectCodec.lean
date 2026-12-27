import Mathlib.Data.List.Range
import Mathlib.Data.List.Perm.Basic
import Mathlib.Data.List.Nodup
import Mathlib.Data.List.GetD

/-!
# `av_server.objcodec`: byte-lane grouping and the `avz1` header

Grouping reorders a block lane by lane before compression; ungrouping is its exact inverse for every length and stride. The
C++ kernels run the same cases. The header round-trips, and a header with a wrong magic, codec or stride is refused.
-/

namespace AetherVaultFormal.ObjectCodec

/-- The positions of lane `l`: `l`, `l + s`, `l + 2s`, ... below `n`. -/
def lane (n s l : Nat) : List Nat := (List.range n).filter (fun i => i % s == l)

/-- The order in which grouping writes the positions. -/
def order (n s : Nat) : List Nat := (List.range s).flatMap (lane n s)

def group (s : Nat) (x : List Nat) : List Nat := (order x.length s).map (fun i => x.getD i 0)

def ungroup (s : Nat) (g : List Nat) : List Nat :=
  (List.range g.length).map (fun i => g.getD ((order g.length s).idxOf i) 0)

theorem mem_lane (n s l i : Nat) : i ∈ lane n s l ↔ i < n ∧ i % s = l := by
  simp [lane, List.mem_filter, List.mem_range]

theorem mem_order (n s i : Nat) (hs : 0 < s) : i ∈ order n s ↔ i < n := by
  simp only [order, List.mem_flatMap, List.mem_range]
  constructor
  · rintro ⟨l, _, h⟩
    exact ((mem_lane n s l i).mp h).1
  · intro h
    exact ⟨i % s, Nat.mod_lt _ hs, (mem_lane n s _ i).mpr ⟨h, rfl⟩⟩

theorem nodup_order (n s : Nat) : (order n s).Nodup := by
  unfold order
  rw [List.nodup_flatMap]
  refine ⟨fun l _ => List.Nodup.filter _ List.nodup_range, ?_⟩
  refine List.Pairwise.imp ?_ (List.nodup_range (n := s))
  intro a b hab i ha hb
  have h1 := ((mem_lane n s a i).mp ha).2
  have h2 := ((mem_lane n s b i).mp hb).2
  exact hab (h1.symm.trans h2)

theorem length_order (n s : Nat) (hs : 0 < s) : (order n s).length = n := by
  have h : (order n s).Perm (List.range n) := by
    rw [List.perm_ext_iff_of_nodup (nodup_order n s) List.nodup_range]
    intro a
    rw [mem_order n s a hs, List.mem_range]
  simpa using h.length_eq

theorem length_group (s : Nat) (x : List Nat) (hs : 0 < s) : (group s x).length = x.length := by
  simp [group, length_order _ _ hs]

/-- Ungrouping what was grouped gives the block back, whatever its length. -/
theorem ungroup_group (s : Nat) (x : List Nat) (hs : 0 < s) : ungroup s (group s x) = x := by
  unfold ungroup
  rw [length_group s x hs]
  apply List.ext_getElem
  · simp
  intro i h1 h2
  have hmem : i ∈ order x.length s := (mem_order _ _ _ hs).mpr h2
  have hidx : (order x.length s).idxOf i < (order x.length s).length := List.idxOf_lt_length_of_mem hmem
  have hg : (order x.length s).idxOf i < (group s x).length := by simpa [group] using hidx
  rw [List.getElem_map, List.getElem_range, List.getD_eq_getElem _ _ hg]
  simp only [group, List.getElem_map, List.getElem_idxOf hidx]
  rw [List.getD_eq_getElem _ _ h2]

def magic : List Nat := [65, 86, 90, 1]

def bytesLE : Nat → Nat → List Nat
  | 0, _ => []
  | k + 1, v => v % 256 :: bytesLE k (v / 256)

def fromLE : List Nat → Nat
  | [] => 0
  | b :: r => b + 256 * fromLE r

def header (codec stride raw : Nat) : List Nat := magic ++ [codec, stride] ++ bytesLE 8 raw

def validKind (codec stride : Nat) : Bool :=
  (codec == 0 || codec == 1) && (stride == 1 || stride == 2 || stride == 4) && !(codec == 0 && stride != 1)

def parse : List Nat → Option (Nat × Nat × Nat)
  | a :: b :: c :: d :: codec :: stride :: rest =>
    if [a, b, c, d] == magic && decide (8 ≤ rest.length) && validKind codec stride then
      some (codec, stride, fromLE (rest.take 8))
    else none
  | _ => none

theorem length_bytesLE : ∀ k v, (bytesLE k v).length = k
  | 0, _ => rfl
  | k + 1, v => by simp [bytesLE, length_bytesLE k]

theorem fromLE_bytesLE : ∀ k v, v < 256 ^ k → fromLE (bytesLE k v) = v
  | 0, v, h => by simp at h; simp [bytesLE, fromLE, h]
  | k + 1, v, h => by
    have : v / 256 < 256 ^ k := by
      apply Nat.div_lt_of_lt_mul
      rw [Nat.pow_succ, Nat.mul_comm] at h
      exact h
    simp only [bytesLE, fromLE, fromLE_bytesLE k _ this]
    exact Nat.mod_add_div v 256

theorem header_round_trip (codec stride raw : Nat) (hk : validKind codec stride = true) (hr : raw < 256 ^ 8) :
    parse (header codec stride raw) = some (codec, stride, raw) := by
  have hl := length_bytesLE 8 raw
  have ht : (bytesLE 8 raw).take 8 = bytesLE 8 raw := List.take_of_length_le (by omega)
  simp [header, magic, parse, hk, hl, ht, fromLE_bytesLE 8 raw hr]

theorem accepted_has_magic_and_a_known_kind (buf : List Nat) (codec stride raw : Nat) (h : parse buf = some (codec, stride, raw)) :
    buf.take 4 = magic ∧ validKind codec stride = true := by
  unfold parse at h
  split at h
  · split at h
    · rename_i hc
      simp only [Bool.and_eq_true, beq_iff_eq] at hc
      simp only [Option.some.injEq, Prod.mk.injEq] at h
      obtain ⟨h1, h2, _⟩ := h
      subst h1 h2
      exact ⟨by simpa using hc.1.1, hc.2⟩
    · cases h
  · cases h

example : group 2 [0, 1, 2, 3, 4] = [0, 2, 4, 1, 3] := by decide
example : ungroup 4 (group 4 [9, 8, 7, 6, 5, 4]) = [9, 8, 7, 6, 5, 4] := by decide

/-- Drops the frames that lie entirely before `start` and returns the rest with the offset that is left inside them. -/
def skip {α : Type} : List (List α) → Nat → List (List α) × Nat
  | [], start => ([], start)
  | f :: rest, start => if f.length ≤ start then skip rest (start - f.length) else (f :: rest, start)

def range {α : Type} (frames : List (List α)) (start len : Nat) : List α :=
  ((skip frames start).1.flatten.drop (skip frames start).2).take len

theorem skip_drop {α : Type} (frames : List (List α)) (start : Nat) :
    (skip frames start).1.flatten.drop (skip frames start).2 = frames.flatten.drop start := by
  induction frames generalizing start with
  | nil => rfl
  | cons f rest ih =>
    unfold skip
    split
    · next h => rw [ih, List.flatten_cons, List.drop_append, List.drop_of_length_le h, List.nil_append]
    · rfl

/-- Skipping whole frames and reading from what is left gives the same bytes as reading the joined object. -/
theorem range_eq {α : Type} (frames : List (List α)) (start len : Nat) :
    range frames start len = (frames.flatten.drop start).take len := by
  unfold range
  rw [skip_drop]

end AetherVaultFormal.ObjectCodec
