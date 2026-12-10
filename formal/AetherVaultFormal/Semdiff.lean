import Mathlib.Data.List.Basic
import Mathlib.Algebra.BigOperators.Group.List.Basic

/-!
# `semdiff.diff_trees`: what moved between two trees

A tree maps a path to an optional entry. Over the paths of both trees, a file is added (only in the new tree), removed
(only in the old) or changed (in both, with different hashes); the rest are unchanged. Layer and chunk counts follow
the Python: a layer moved when its hash differs from the same-named layer of the old entry, a chunk is reused when its
hash is in the old entry's chunks.
-/

namespace AetherVaultFormal.Semdiff

structure Entry where
  hash : Nat
  size : Nat
  layers : List (Nat × Nat × Nat)   -- (name, hash, size)
  chunks : List (Nat × Nat)         -- (hash, size)

abbrev Tree := String → Option Entry

def isAdded (old new : Tree) (p : String) : Bool := (old p).isNone && (new p).isSome
def isRemoved (old new : Tree) (p : String) : Bool := (old p).isSome && (new p).isNone
def isChanged (old new : Tree) (p : String) : Bool :=
  match old p, new p with
  | some a, some b => a.hash != b.hash
  | _, _ => false
def isUnchanged (old new : Tree) (p : String) : Bool :=
  match old p, new p with
  | some a, some b => a.hash == b.hash
  | _, _ => false

def added (ps : List String) (old new : Tree) : List String := ps.filter (isAdded old new)
def removed (ps : List String) (old new : Tree) : List String := ps.filter (isRemoved old new)
def changed (ps : List String) (old new : Tree) : List String := ps.filter (isChanged old new)

def bytes (ps : List String) (t : Tree) : Nat := (ps.map fun p => ((t p).map (·.size)).getD 0).sum

/-- Names of the new entry's layers whose hash differs from the old entry's layer of that name. -/
def movedLayers (old new : Option Entry) : List (Nat × Nat × Nat) :=
  match new with
  | none => []
  | some n => n.layers.filter fun l =>
      match old with
      | none => true
      | some o => !(o.layers.any fun m => m.1 == l.1 && m.2.1 == l.2.1)

def layersChanged (old new : Option Entry) : Nat := (movedLayers old new).length
def layersTotal (new : Option Entry) : Nat := ((new.map (·.layers)).getD []).length
def bytesChanged (old new : Option Entry) : Nat := ((movedLayers old new).map fun l => l.2.2).sum

def chunkHashes (e : Option Entry) : List Nat := ((e.map (·.chunks)).getD []).map Prod.fst

def newChunks (old new : Option Entry) : Nat := ((chunkHashes new).filter fun h => !(chunkHashes old).contains h).length
def reusedChunks (old new : Option Entry) : Nat := ((chunkHashes new).filter fun h => (chunkHashes old).contains h).length

theorem diff_self_empty (ps : List String) (t : Tree) :
    added ps t t = [] ∧ removed ps t t = [] ∧ changed ps t t = [] := by
  refine ⟨?_, ?_, ?_⟩ <;> simp only [added, removed, changed, List.filter_eq_nil_iff] <;> intro p _ <;>
    cases h : t p <;> simp [isAdded, isRemoved, isChanged, h]

theorem bne_symm_nat (a b : Nat) : (a != b) = (b != a) := by
  apply Bool.eq_iff_iff.2
  rw [bne_iff_ne, bne_iff_ne]
  exact ⟨fun h e => h e.symm, fun h e => h e.symm⟩

theorem changed_symm (old new : Tree) (p : String) : isChanged old new p = isChanged new old p := by
  unfold isChanged
  cases ho : old p <;> cases hn : new p <;> simp
  exact bne_symm_nat _ _

theorem diff_reverse_swaps (ps : List String) (old new : Tree) :
    added ps old new = removed ps new old ∧ removed ps old new = added ps new old ∧
      changed ps old new = changed ps new old := by
  refine ⟨?_, ?_, ?_⟩ <;> apply List.filter_congr <;> intro p _
  · unfold isAdded isRemoved; simp [Bool.and_comm]
  · unfold isAdded isRemoved; simp [Bool.and_comm]
  · exact changed_symm old new p

/-- The four classes never overlap. -/
theorem classes_disjoint (old new : Tree) (p : String) :
    ¬(isAdded old new p = true ∧ isRemoved old new p = true) ∧ ¬(isAdded old new p = true ∧ isChanged old new p = true) ∧
      ¬(isRemoved old new p = true ∧ isChanged old new p = true) ∧ ¬(isChanged old new p = true ∧ isUnchanged old new p = true) := by
  cases ho : old p <;> cases hn : new p <;> simp [isAdded, isRemoved, isChanged, isUnchanged, ho, hn]

/-- Every path present on either side is in exactly one class. -/
theorem classes_cover (old new : Tree) (p : String) (h : (old p).isSome ∨ (new p).isSome) :
    isAdded old new p = true ∨ isRemoved old new p = true ∨ isChanged old new p = true ∨ isUnchanged old new p = true := by
  cases ho : old p <;> cases hn : new p <;> simp [isAdded, isRemoved, isChanged, isUnchanged, ho, hn] at h ⊢
  rename_i a b
  by_cases e : a.hash = b.hash <;> simp [e]

theorem layers_changed_le_total (old new : Option Entry) (hd : True) : layersChanged old new ≤ layersTotal new := by
  unfold layersChanged layersTotal movedLayers
  cases new with
  | none => simp
  | some n => simp only [Option.map_some, Option.getD_some]; exact List.length_filter_le _ _

theorem no_old_layers_all_moved (n : Entry) : layersChanged none (some n) = layersTotal (some n) := by
  simp [layersChanged, layersTotal, movedLayers]

theorem same_entry_moves_nothing (e : Entry) (hn : (e.layers.map (·.1)).Nodup) : layersChanged (some e) (some e) = 0 := by
  simp only [layersChanged, movedLayers, List.length_eq_zero_iff, List.filter_eq_nil_iff]
  intro l hl
  have : (e.layers.any fun m => m.1 == l.1 && m.2.1 == l.2.1) = true := List.any_eq_true.mpr ⟨l, hl, by simp⟩
  simp [this]

theorem chunks_partition (old new : Option Entry) : newChunks old new + reusedChunks old new = (chunkHashes new).length := by
  unfold newChunks reusedChunks
  have := List.length_eq_length_filter_add (l := chunkHashes new) (fun h => (chunkHashes old).contains h)
  simp at this ⊢
  omega

theorem no_old_chunks_all_new (n : Entry) : reusedChunks none (some n) = 0 := by
  simp [reusedChunks, chunkHashes]

end AetherVaultFormal.Semdiff
