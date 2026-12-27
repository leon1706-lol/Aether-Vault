/-!
# `av_driver.rules.archive`: which archive members are shown

Members are (start, stored bytes, real bytes), checked in order of their start. An accepted list lies inside the archive,
its members share no byte, and none unpacks to more than the ratio allows.
-/

namespace AetherVaultFormal.DriverArchive

abbrev Extent := Nat × Nat × Nat

def chain (size ratio : Nat) : Nat → List Extent → Bool
  | _, [] => true
  | last, (start, stored, real) :: rest =>
    decide (start + stored ≤ size) && decide (last ≤ start) && decide (real ≤ stored * ratio)
      && chain size ratio (start + stored) rest

def accepted (size count ratio : Nat) (sorted : List Extent) : Bool :=
  decide (sorted.length ≤ count) && chain size ratio 0 sorted

theorem chain_after (size ratio : Nat) (last : Nat) (l : List Extent) (h : chain size ratio last l = true) :
    ∀ e ∈ l, last ≤ e.1 ∧ e.1 + e.2.1 ≤ size ∧ e.2.2 ≤ e.2.1 * ratio := by
  induction l generalizing last with
  | nil => simp
  | cons x rest ih =>
    obtain ⟨s, t, r⟩ := x
    simp only [chain, Bool.and_eq_true, decide_eq_true_eq] at h
    obtain ⟨⟨⟨h1, h2⟩, h3⟩, h4⟩ := h
    intro e he
    rcases List.mem_cons.mp he with rfl | hm
    · exact ⟨h2, h1, h3⟩
    · have := ih _ h4 e hm
      exact ⟨by omega, this.2.1, this.2.2⟩

theorem chain_disjoint (size ratio : Nat) (last : Nat) (l : List Extent) (h : chain size ratio last l = true) :
    l.Pairwise (fun a b => a.1 + a.2.1 ≤ b.1) := by
  induction l generalizing last with
  | nil => exact List.Pairwise.nil
  | cons x rest ih =>
    obtain ⟨s, t, r⟩ := x
    simp only [chain, Bool.and_eq_true, decide_eq_true_eq] at h
    obtain ⟨_, h4⟩ := h
    exact List.Pairwise.cons (fun b hb => (chain_after _ _ _ _ h4 b hb).1) (ih _ h4)

theorem accepted_members_lie_inside (size count ratio : Nat) (l : List Extent) (h : accepted size count ratio l = true) :
    ∀ e ∈ l, e.1 + e.2.1 ≤ size ∧ e.2.2 ≤ e.2.1 * ratio := by
  simp only [accepted, Bool.and_eq_true] at h
  intro e he
  exact (chain_after _ _ _ _ h.2 e he).2

theorem accepted_members_share_no_byte (size count ratio : Nat) (l : List Extent) (h : accepted size count ratio l = true) :
    l.Pairwise (fun a b => a.1 + a.2.1 ≤ b.1) := by
  simp only [accepted, Bool.and_eq_true] at h
  exact chain_disjoint _ _ _ _ h.2

theorem accepted_count_is_bounded (size count ratio : Nat) (l : List Extent) (h : accepted size count ratio l = true) :
    l.length ≤ count := by
  simp only [accepted, Bool.and_eq_true, decide_eq_true_eq] at h
  exact h.1

example : accepted 100 2 10 [(0, 10, 50), (10, 5, 5)] = true ∧ accepted 100 2 10 [(0, 10, 50), (9, 5, 5)] = false := by decide

end AetherVaultFormal.DriverArchive
