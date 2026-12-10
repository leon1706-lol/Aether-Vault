import Mathlib.Data.List.Basic

/-!
# Sandbox: job/pod names and `verify_spec_against_manifest`
-/

namespace AetherVaultFormal.SandboxNames

/-- `prefix + job_id`; a DNS-1123 label needs only [a-z0-9-] and at most 63 characters. -/
def name (pre id : List Char) : List Char := pre ++ id

def dnsChar (c : Char) : Bool := ('a' ≤ c && c ≤ 'z') || ('0' ≤ c && c ≤ '9') || c == '-'

theorem pod_name_dns1123 (pre id : List Char) (hp : ∀ c ∈ pre, dnsChar c = true) (hi : ∀ c ∈ id, dnsChar c = true) :
    ∀ c ∈ name pre id, dnsChar c = true := by
  intro c hc
  rcases List.mem_append.mp hc with h | h
  · exact hp c h
  · exact hi c h

theorem pod_name_len_le_63 (pre id : List Char) (h : pre.length + id.length ≤ 63) : (name pre id).length ≤ 63 := by
  simp [name]; omega

theorem name_distinct_ids (pre a b : List Char) (h : name pre a = name pre b) : a = b := by
  simpa [name] using h

structure Spec where
  rwMounts : List Bool     -- one entry per rw mount: covered by a writable_paths glob?
  bridge : Bool
  gpu : Bool

structure Manifest where
  networkNone : Bool
  gpuGranted : Bool

def verify (s : Spec) (m : Manifest) : Bool :=
  s.rwMounts.all id && !(s.bridge && m.networkNone) && !(s.gpu && !m.gpuGranted)

theorem verify_iff_all_fields_match (s : Spec) (m : Manifest) :
    verify s m = true ↔ (∀ c ∈ s.rwMounts, c = true) ∧ ¬(s.bridge = true ∧ m.networkNone = true) ∧
      ¬(s.gpu = true ∧ m.gpuGranted = false) := by
  unfold verify
  simp [List.all_eq_true]
  cases s.bridge <;> cases m.networkNone <;> cases s.gpu <;> cases m.gpuGranted <;> simp

theorem uncovered_rw_mount_refused (s : Spec) (m : Manifest) (h : false ∈ s.rwMounts) : verify s m = false := by
  unfold verify
  have : s.rwMounts.all id = false := by
    cases hh : s.rwMounts.all id
    · rfl
    · have := List.all_eq_true.mp hh false h
      simp at this
  simp [this]

theorem no_network_grant_means_no_bridge (s : Spec) (h : s.bridge = true) : verify s ⟨true, true⟩ = false := by
  simp [verify, h]

end AetherVaultFormal.SandboxNames
