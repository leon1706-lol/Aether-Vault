/-!
# `av_driver.rules.protect`: protection of cached objects for a job

A hold is (expires, released, id). It keeps its object while it is not released and now is before its expiry. After every hold
has ended nothing is kept, so the cache can always get back within its limit.
-/

namespace AetherVaultFormal.DriverJobExpiry

def active (now expires : Nat) (released : Bool) : Bool := !released && decide (now < expires)

def kept (now : Nat) (hs : List (Nat × Bool × Nat)) : List Nat :=
  (hs.filter (fun h => active now h.1 h.2.1)).map (·.2.2)

theorem mem_kept (now : Nat) (hs : List (Nat × Bool × Nat)) (i : Nat) :
    i ∈ kept now hs ↔ ∃ h ∈ hs, h.2.2 = i ∧ active now h.1 h.2.1 = true := by
  simp only [kept, List.mem_map, List.mem_filter]
  constructor
  · rintro ⟨f, ⟨hf, hl⟩, h⟩
    exact ⟨f, hf, h, hl⟩
  · rintro ⟨f, hf, h, hl⟩
    exact ⟨f, ⟨hf, hl⟩, h⟩

theorem released_never_protects (now e i : Nat) : kept now [(e, true, i)] = [] := by simp [kept, active]

theorem expired_never_protects (now e i : Nat) (b : Bool) (h : e ≤ now) : kept now [(e, b, i)] = [] := by
  simp [kept, active]; omega

theorem earlier_is_still_kept (t1 t2 : Nat) (hs : List (Nat × Bool × Nat)) (i : Nat) (ht : t1 ≤ t2)
    (h : i ∈ kept t2 hs) : i ∈ kept t1 hs := by
  rw [mem_kept] at *
  obtain ⟨x, hx, h1, h2⟩ := h
  refine ⟨x, hx, h1, ?_⟩
  have h2' : x.2.1 = false ∧ t2 < x.1 := by simpa [active] using h2
  have : active t1 x.1 x.2.1 = true := by simp [active, h2'.1]; omega
  exact this

theorem nothing_kept_after_all_end (now : Nat) (hs : List (Nat × Bool × Nat)) (h : ∀ x ∈ hs, x.1 ≤ now) :
    kept now hs = [] := by
  apply List.eq_nil_of_length_eq_zero
  simp only [kept, List.length_map]
  rw [List.length_eq_zero_iff, List.filter_eq_nil_iff]
  intro x hx
  have := h x hx
  simp [active]; omega

example : kept 5 [(10, false, 1), (3, false, 2), (10, true, 3), (9, false, 1)] = [1, 1] := by decide
example : kept 10 [(10, false, 1)] = [] := by decide

end AetherVaultFormal.DriverJobExpiry
