import Mathlib.Data.Rat.Defs
import Mathlib.Tactic.Linarith
import Mathlib.Algebra.Order.Field.Rat

/-!
# `machine.hardware_class` and the secret gate of `av migrate`
-/

namespace AetherVaultFormal.MachineRemap

inductive Cls | lowmem | workstation | default
  deriving DecidableEq

/-- RAM in GB (none = unknown); `gpuUsable` is "a GPU torch can use". Thresholds: 6 and 24 GB. -/
def hardwareClass (ram : Option ℚ) (gpuUsable : Bool) : Cls :=
  match ram with
  | some r => if r < 6 then .lowmem else if 24 ≤ r ∧ gpuUsable = true then .workstation else .default
  | none => .default

theorem lowmem_iff_under_6 (r : ℚ) (g : Bool) : hardwareClass (some r) g = .lowmem ↔ r < 6 := by
  unfold hardwareClass
  by_cases h : r < 6 <;> simp [h]
  split_ifs <;> simp

theorem workstation_needs_24_and_gpu (r : ℚ) (g : Bool) (h : hardwareClass (some r) g = .workstation) :
    24 ≤ r ∧ g = true := by
  unfold hardwareClass at h
  by_cases h1 : r < 6
  · simp [h1] at h
  · by_cases h2 : 24 ≤ r ∧ g = true
    · exact h2
    · simp [h1, h2] at h

/-- More RAM never demotes a workstation. -/
theorem class_thresholds_monotone (r r' : ℚ) (g : Bool) (hle : r ≤ r') (h : hardwareClass (some r) g = .workstation) :
    hardwareClass (some r') g = .workstation := by
  obtain ⟨h1, h2⟩ := workstation_needs_24_and_gpu r g h
  unfold hardwareClass
  have : ¬ r' < 6 := by intro hh; linarith
  simp [this, h2, le_trans h1 hle]

theorem unknown_ram_is_default (g : Bool) : hardwareClass none g = .default := rfl

/-- A file is copied unless it is a secret and `--include-secrets` was not given. -/
def copies (isSecret includeSecrets : Bool) : Bool := !isSecret || includeSecrets

theorem secrets_never_copied_without_flag (s : Bool) (h : s = true) : copies s false = false := by simp [copies, h]

theorem non_secrets_always_copied (inc : Bool) : copies false inc = true := by simp [copies]

/-- With no replacements, `remap_text` is the identity. -/
def remapNone (text : List Char) : List Char := text

theorem empty_table_identity (t : List Char) : remapNone t = t := rfl

end AetherVaultFormal.MachineRemap
