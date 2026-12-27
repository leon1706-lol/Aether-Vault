/-!
# `av_driver.rules.seal`: sealed job inputs

A job starts only from an unchanged, live bundle whose version holds exactly the sealed files, so nothing it can read
was left out of the seal.
-/

namespace AetherVaultFormal.DriverSeal

abbrev File := Nat × Nat

def within (files allowed : List File) : Bool := files.all (fun f => allowed.contains f)

def runnable (unchanged released : Bool) (now expires : Nat) (sealed tree : List File) : Bool :=
  unchanged && !released && decide (now < expires) && within tree sealed && within sealed tree

theorem within_iff (files allowed : List File) : within files allowed = true ↔ ∀ f ∈ files, f ∈ allowed := by
  simp [within]

theorem a_runnable_job_is_unchanged_and_live (u r : Bool) (now expires : Nat) (s t : List File)
    (h : runnable u r now expires s t = true) : u = true ∧ r = false ∧ now < expires := by
  simp only [runnable, Bool.and_eq_true, Bool.not_eq_true', decide_eq_true_eq] at h
  exact ⟨h.1.1.1.1, h.1.1.1.2, h.1.1.2⟩

theorem a_runnable_job_sees_exactly_the_sealed_files (u r : Bool) (now expires : Nat) (s t : List File)
    (h : runnable u r now expires s t = true) : ∀ f, f ∈ t ↔ f ∈ s := by
  simp only [runnable, Bool.and_eq_true] at h
  intro f
  exact ⟨(within_iff t s).mp h.1.2 f, (within_iff s t).mp h.2 f⟩

theorem whatever_is_read_was_sealed (u r : Bool) (now expires : Nat) (s t read : List File)
    (h : runnable u r now expires s t = true) (hr : within read t = true) : within read s = true := by
  rw [within_iff] at hr ⊢
  exact fun f hf => (a_runnable_job_sees_exactly_the_sealed_files u r now expires s t h f).mp (hr f hf)

theorem a_released_or_expired_job_never_runs (u : Bool) (now expires : Nat) (s t : List File) :
    runnable u true now expires s t = false ∧ (expires ≤ now → runnable u false now expires s t = false) := by
  refine ⟨by simp [runnable], fun h => ?_⟩
  have : ¬ now < expires := by omega
  simp [runnable, this]

example : runnable true false 1 2 [(1, 1)] [(1, 1)] = true ∧ runnable true false 1 2 [(1, 1)] [(1, 2)] = false := by decide

end AetherVaultFormal.DriverSeal
