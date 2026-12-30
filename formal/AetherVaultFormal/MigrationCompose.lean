/-!
# `av_integrations.rules.compose.join`: every revision once, links only where the run named the commit
-/

namespace AetherVaultFormal.MigrationCompose

/-- A run of a system (numbered from 1; 0 is the history itself), with the commit it names. -/
structure Run where
  system : Nat
  id : Nat
  commit : Option Nat

def items (history : List Nat) (runs : List Run) : List (Nat × Nat) :=
  history.map (fun r => (0, r)) ++ runs.map (fun r => (r.system, r.id))

def linkOf (history : List Nat) (r : Run) : Option (Nat × Nat × Nat) :=
  match r.commit with
  | none => none
  | some c => if c ∈ history then some (r.system, r.id, c) else none

def links (history : List Nat) (runs : List Run) : List (Nat × Nat × Nat) := runs.filterMap (linkOf history)

/-- Nothing is lost and nothing is added. -/
theorem every_item_once (history : List Nat) (runs : List Run) :
    (items history runs).length = history.length + runs.length := by
  simp [items]

theorem history_kept (history : List Nat) (runs : List Run) (r : Nat) (h : r ∈ history) :
    (0, r) ∈ items history runs := by
  simp [items, h]

theorem run_kept (history : List Nat) (runs : List Run) (r : Run) (h : r ∈ runs) :
    (r.system, r.id) ∈ items history runs := by
  simp only [items, List.mem_append, List.mem_map]
  exact Or.inr ⟨r, h, rfl⟩

/-- A link exists only when the source named that very commit, and the commit is here. -/
theorem link_only_named (history : List Nat) (runs : List Run) (l : Nat × Nat × Nat) (h : l ∈ links history runs) :
    ∃ r ∈ runs, r.system = l.1 ∧ r.id = l.2.1 ∧ r.commit = some l.2.2 ∧ l.2.2 ∈ history := by
  simp only [links, List.mem_filterMap] at h
  obtain ⟨r, hr, hl⟩ := h
  unfold linkOf at hl
  split at hl
  · cases hl
  · rename_i c hc
    split at hl
    · rename_i hm
      cases hl
      exact ⟨r, hr, rfl, rfl, hc, hm⟩
    · cases hl

end AetherVaultFormal.MigrationCompose
