import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.config`: which configuration entries are accepted

A limit is accepted only if the key is in the table and the value lies between the key's lowest and highest allowed value.
An unknown key is refused, so a stray key can never loosen a limit.
-/

namespace AetherVaultFormal.DriverConfig

abbrev Table := List (String × Int × Int)

def limitOk (lo hi v : Int) : Bool := decide (lo ≤ v ∧ v ≤ hi)

def entryOk (table : Table) (k : String) (v : Int) : Bool :=
  match table.find? (fun e => e.1 == k) with
  | none => false
  | some e => limitOk e.2.1 e.2.2 v

def allOk (table : Table) (entries : List (String × Int)) : Bool :=
  entries.all fun e => entryOk table e.1 e.2

theorem unknown_refused (table : Table) (k : String) (v : Int) (h : ∀ e ∈ table, (e.1 == k) = false) :
    entryOk table k v = false := by
  have : table.find? (fun e => e.1 == k) = none := by
    rw [List.find?_eq_none]
    intro e he
    simp [h e he]
  simp [entryOk, this]

theorem accepted_in_range (table : Table) (k : String) (v : Int) (h : entryOk table k v = true) :
    ∃ e ∈ table, e.1 = k ∧ e.2.1 ≤ v ∧ v ≤ e.2.2 := by
  unfold entryOk at h
  cases hf : table.find? (fun e => e.1 == k) with
  | none => simp [hf] at h
  | some e =>
    rw [hf] at h
    simp only [limitOk, decide_eq_true_eq] at h
    have hmem := List.mem_of_find?_eq_some hf
    have hk := List.find?_some hf
    exact ⟨e, hmem, by simpa using hk, h.1, h.2⟩

theorem all_ok_each (table : Table) (entries : List (String × Int)) (h : allOk table entries = true) :
    ∀ e ∈ entries, entryOk table e.1 e.2 = true := by
  intro e he
  simp only [allOk, List.all_eq_true] at h
  exact h e he

theorem no_entries_ok (table : Table) : allOk table [] = true := by simp [allOk]

example : entryOk [("workers", 1, 512)] "workers" 8 = true := by decide
example : entryOk [("workers", 1, 512)] "workers" 0 = false := by decide
example : entryOk [("workers", 1, 512)] "ghost" 1 = false := by decide

end AetherVaultFormal.DriverConfig
