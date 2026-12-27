/-!
# `av_driver.rules.share`: one copy on the card for several programs

The memory is freed only when nobody uses it, a freed copy is never handed out again, and a program that died no longer keeps it.
-/

namespace AetherVaultFormal.DriverShare

structure State where
  users : List Nat := []
  freed : Bool := false
deriving DecidableEq, Repr

def join (s : State) (p : Nat) : State × Bool :=
  if s.freed then (s, false) else (⟨if s.users.contains p then s.users else s.users ++ [p], false⟩, true)

def leave (s : State) (p : Nat) : State :=
  if s.users.contains p then
    let rest := s.users.filter (· != p)
    ⟨rest, s.freed || rest.isEmpty⟩
  else s

def reap (s : State) (alive : List Nat) : State :=
  let rest := s.users.filter (fun u => alive.contains u)
  ⟨rest, s.freed || (!s.users.isEmpty && rest.isEmpty)⟩

def Inv (s : State) : Prop := s.freed = true → s.users = []

theorem join_inv (s : State) (p : Nat) (h : Inv s) : Inv (join s p).1 := by
  unfold join
  split
  · exact h
  · intro c; simp at c

theorem leave_inv (s : State) (p : Nat) (h : Inv s) : Inv (leave s p) := by
  unfold leave
  split
  · rename_i hm
    intro c
    simp only [Bool.or_eq_true, List.isEmpty_iff] at c
    rcases c with c | c
    · simp [h c]
    · exact c
  · exact h

theorem reap_inv (s : State) (alive : List Nat) (h : Inv s) : Inv (reap s alive) := by
  intro c
  simp only [reap, Bool.or_eq_true, Bool.and_eq_true, List.isEmpty_iff] at c ⊢
  rcases c with c | c
  · simp [h c]
  · exact c.2

theorem a_freed_copy_is_not_handed_out (s : State) (p : Nat) (h : s.freed = true) : (join s p).2 = false := by
  simp [join, h]

theorem a_dead_program_is_not_kept (s : State) (alive : List Nat) : ∀ u ∈ (reap s alive).users, u ∈ alive := by
  intro u hu
  simp [reap] at hu
  exact hu.2

theorem someone_using_it_keeps_it (s : State) (p q : Nat) (hf : s.freed = false) (hq : q ∈ s.users) (hne : q ≠ p) :
    (leave s p).freed = false ∧ q ∈ (leave s p).users := by
  unfold leave
  split
  · have m : q ∈ s.users.filter (· != p) := by simp [hq, hne]
    refine ⟨?_, m⟩
    simp only [hf, Bool.false_or]
    cases e : s.users.filter (· != p) with
    | nil => rw [e] at m; simp at m
    | cons => rfl
  · exact ⟨hf, hq⟩

-- a shared copy gets freed once its last user leaves
example : (leave (join {} 1).1 1).freed = true := by decide

end AetherVaultFormal.DriverShare
