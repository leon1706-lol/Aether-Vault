/-!
# `av_driver.rules.cacheindex`: rebuilding the cache index

Only a regular file named like a digest becomes an entry. A rebuild restores sizes and nothing else: grants are not trusted back,
and a listed entry is served only if its bytes are intact (the first open after a rebuild hashes them).
-/

namespace AetherVaultFormal.DriverIndexRebuild

def listed (nameLen : Nat) (isFile : Bool) : Bool := isFile && nameLen == 64

def rebuild (fs : List (Nat × Nat × Bool)) : List Nat :=
  (fs.filter (fun f => listed f.2.1 f.2.2)).map (·.1)

def grantsAfter (_gs : List (Nat × Nat)) : List (Nat × Nat) := []

def usable (nameLen : Nat) (isFile intact : Bool) : Bool := listed nameLen isFile && intact

theorem mem_rebuild (fs : List (Nat × Nat × Bool)) (i : Nat) :
    i ∈ rebuild fs ↔ ∃ f ∈ fs, f.1 = i ∧ listed f.2.1 f.2.2 = true := by
  simp only [rebuild, List.mem_map, List.mem_filter]
  constructor
  · rintro ⟨f, ⟨hf, hl⟩, h⟩
    exact ⟨f, hf, h, hl⟩
  · rintro ⟨f, hf, h, hl⟩
    exact ⟨f, ⟨hf, hl⟩, h⟩

theorem rebuild_adds_nothing (fs : List (Nat × Nat × Bool)) (i : Nat) (h : i ∈ rebuild fs) : ∃ f ∈ fs, f.1 = i := by
  obtain ⟨f, hf, h1, _⟩ := (mem_rebuild fs i).1 h
  exact ⟨f, hf, h1⟩

theorem rebuild_length_le (fs : List (Nat × Nat × Bool)) : (rebuild fs).length ≤ fs.length := by
  simp [rebuild]
  exact List.length_filter_le _ _

theorem rebuild_grants_nothing (gs : List (Nat × Nat)) : grantsAfter gs = [] := rfl

theorem no_rights_gained (gs : List (Nat × Nat)) (g : Nat × Nat) : g ∉ grantsAfter gs := by simp [grantsAfter]

theorem usable_is_listed_and_intact (n : Nat) (f i : Bool) (h : usable n f i = true) : listed n f = true ∧ i = true := by
  simpa [usable] using h

theorem nonfile_never_listed (n : Nat) : listed n false = false := by simp [listed]

theorem odd_name_never_listed (n : Nat) (hn : n ≠ 64) (f : Bool) : listed n f = false := by simp [listed, hn]

example : rebuild [(1, 64, true), (2, 63, true), (3, 64, false), (4, 64, true)] = [1, 4] := by decide
example : usable 64 true false = false := by decide

end AetherVaultFormal.DriverIndexRebuild
