/-!
# `av_driver.rules.ring`: GPU staging buffers

A buffer is never handed out while a copy from it is running, no buffer is ever lost or doubled, so at most as many copies
run as there are buffers, and results come out in the order they were asked for.
-/

namespace AetherVaultFormal.DriverRing

structure State where
  free : List Nat
  running : List (Nat × Nat)
deriving Repr

def new (n : Nat) : State := ⟨List.range n, []⟩

def submit (s : State) (seq : Nat) : State × Option Nat :=
  match s.free with
  | [] => (s, none)
  | b :: r => (⟨r, s.running ++ [(b, seq)]⟩, some b)

def complete (s : State) (b : Nat) : State :=
  if s.running.all (fun p => p.1 != b) then s
  else ⟨s.free ++ [b], s.running.filter (fun p => p.1 != b)⟩

def buffers (s : State) : List Nat := s.free ++ s.running.map (·.1)

/-- Every buffer is in exactly one place. -/
def Good (s : State) : Prop := (buffers s).Nodup

theorem new_good (n : Nat) : Good (new n) := by simp [Good, buffers, new, List.nodup_range]

theorem submit_perm (s : State) (seq : Nat) : List.Perm (buffers (submit s seq).1) (buffers s) := by
  unfold submit
  split
  · exact List.Perm.refl _
  · rename_i b r h
    simp only [buffers, h, List.map_append, List.map_cons, List.map_nil]
    rw [← List.append_assoc]
    exact List.perm_append_singleton b _

theorem submit_good (s : State) (seq : Nat) (g : Good s) : Good (submit s seq).1 := (submit_perm s seq).nodup_iff.mpr g

theorem handed_out_is_not_in_flight (s : State) (seq b : Nat) (g : Good s) (h : (submit s seq).2 = some b) :
    b ∉ s.running.map (·.1) := by
  unfold submit at h
  split at h
  · simp at h
  · rename_i x r hf
    simp at h
    subst h
    unfold Good buffers at g
    rw [hf, List.nodup_append] at g
    intro hm
    exact g.2.2 x List.mem_cons_self x hm rfl

theorem complete_good (s : State) (b : Nat) (g : Good s) : Good (complete s b) := by
  unfold complete
  split
  · exact g
  · rename_i h
    have hb : b ∈ s.running.map (·.1) := by
      rw [Bool.not_eq_true, List.all_eq_false] at h
      obtain ⟨p, hp, hne⟩ := h
      simp at hne
      exact List.mem_map.mpr ⟨p, hp, hne⟩
    unfold Good buffers at g ⊢
    simp only
    have hsub : ((s.running.filter (fun p => p.1 != b)).map (·.1)).Sublist (s.running.map (·.1)) :=
      (List.filter_sublist).map _
    rw [List.nodup_append] at g
    obtain ⟨hfree, hrun, hdis⟩ := g
    have hnf : b ∉ s.free := fun hf => hdis b hf b hb rfl
    rw [List.nodup_append]
    refine ⟨?_, hrun.sublist hsub, ?_⟩
    · rw [List.nodup_append]
      refine ⟨hfree, by simp, ?_⟩
      intro a ha c hc
      simp at hc
      subst hc
      exact fun e => hnf (e ▸ ha)
    · intro a ha c hc
      rcases List.mem_append.mp ha with ha | ha
      · exact hdis a ha c (hsub.mem hc)
      · simp at ha
        subst ha
        obtain ⟨p, hp, rfl⟩ := List.mem_map.mp hc
        have := (List.mem_filter.mp hp).2
        intro e
        simp [e] at this

theorem copies_never_exceed_buffers (s : State) (n : Nat) (h : (buffers s).length = n) : s.running.length ≤ n := by
  simp [buffers] at h
  omega

/-- The unbroken run of finished sequence numbers that starts at `next`. -/
def deliver (done : List Nat) : Nat → Nat → List Nat
  | 0, _ => []
  | fuel + 1, next => if next ∈ done then next :: deliver done fuel (next + 1) else []

theorem delivered_in_order (done : List Nat) : ∀ (fuel next : Nat),
    deliver done fuel next = (List.range (deliver done fuel next).length).map (· + next)
  | 0, _ => by simp [deliver]
  | fuel + 1, next => by
    unfold deliver
    split
    · have ih := delivered_in_order done fuel (next + 1)
      simp only [List.length_cons, List.range_succ_eq_map, List.map_cons, Nat.zero_add, List.map_map]
      congr 1
      rw [ih]
      simp only [List.length_map, List.length_range]
      apply List.map_congr_left
      intro a _
      simp [Function.comp]
      omega
    · simp

theorem only_finished_are_delivered (done : List Nat) : ∀ (fuel next x : Nat), x ∈ deliver done fuel next → x ∈ done
  | 0, _, _, h => by simp [deliver] at h
  | fuel + 1, next, x, h => by
    unfold deliver at h
    split at h
    · rename_i hn
      rcases List.mem_cons.mp h with rfl | h
      · exact hn
      · exact only_finished_are_delivered done fuel _ x h
    · simp at h

example : Good (new 2) ∧ (submit (new 2) 0).2 = some 0 := ⟨new_good 2, by decide⟩

end AetherVaultFormal.DriverRing
