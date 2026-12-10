import Mathlib.Data.List.Basic

/-!
# `sso_crypto.mask_config` and `sso_common._derive_username`
-/

namespace AetherVaultFormal.MaskConfig

abbrev Str := List Char

def marker : Str := ['*', '*', '*', 'R', 'E', 'D', 'A', 'C', 'T', 'E', 'D', '*', '*', '*']

/-- A config as key/value pairs; `secrets` are the keys that must never leave the server. -/
def mask (secrets : List Nat) (cfg : List (Nat × Str)) : List (Nat × Str) :=
  cfg.map fun kv => if kv.1 ∈ secrets ∧ kv.2 ≠ [] then (kv.1, marker) else kv

theorem mask_never_reveals_secret_fields (secrets : List Nat) (cfg : List (Nat × Str)) (k : Nat) (v : Str)
    (hk : k ∈ secrets) (hv : v ≠ []) (h : (k, v) ∈ mask secrets cfg) : v = marker := by
  unfold mask at h
  obtain ⟨⟨k', v'⟩, hm, he⟩ := List.mem_map.mp h
  by_cases hc : k' ∈ secrets ∧ v' ≠ []
  · rw [if_pos hc] at he
    exact (Prod.mk.inj he).2.symm
  · rw [if_neg hc] at he
    obtain ⟨rfl, rfl⟩ := Prod.mk.inj he
    exact absurd ⟨hk, hv⟩ hc

theorem mask_idempotent (secrets : List Nat) (cfg : List (Nat × Str)) : mask secrets (mask secrets cfg) = mask secrets cfg := by
  unfold mask
  rw [List.map_map]
  apply List.map_congr_left
  intro ⟨k, v⟩ _
  by_cases hc : k ∈ secrets ∧ v ≠ []
  · have hm : marker ≠ [] := by simp [marker]
    simp [hc, hm]
  · simp [hc]

theorem mask_keeps_length (secrets : List Nat) (cfg : List (Nat × Str)) : (mask secrets cfg).length = cfg.length := by
  simp [mask]

def okChar (c : Char) : Bool := ('a' ≤ c && c ≤ 'z') || ('A' ≤ c && c ≤ 'Z') || ('0' ≤ c && c ≤ '9') || c == '_' || c == '.' || c == '-'

/-- `_derive_username`: the sanitised local part when it is non-empty, else `sso-<subject prefix>`. -/
def cand (l : Str) : Str := l.filter okChar

def derive (local_ : Str) (subject : Str) : Str :=
  if (cand local_).isEmpty then ['s', 's', 'o', '-'] ++ subject.take 12 else cand local_

theorem derive_never_empty (l s : Str) : derive l s ≠ [] := by
  unfold derive
  split_ifs with h
  · simp
  · simpa using h

theorem derive_charset (l s : Str) (hs : ∀ c ∈ s, okChar c = true) : ∀ c ∈ derive l s, okChar c = true := by
  intro c hc
  unfold derive at hc
  split_ifs at hc with h
  · rcases List.mem_append.mp hc with h1 | h1
    · simp at h1; rcases h1 with rfl | rfl | rfl <;> simp [okChar]
    · exact hs c (List.mem_of_mem_take h1)
  · exact (List.mem_filter.mp hc).2

end AetherVaultFormal.MaskConfig
