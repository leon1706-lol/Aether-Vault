/-!
# `av_driver.rules.mountstate`: a mount's pinned commit

Events: 0 a branch moved, 1 a push, 2 a failure, 3 a remount to another commit. Only a remount changes what the mount shows, so no
sequence of the other events can change a mounted job's data.
-/

namespace AetherVaultFormal.DriverPinned

def step (commit : Nat) (e : Nat × Nat) : Nat := if e.1 = 3 then e.2 else commit
def run (commit : Nat) (es : List (Nat × Nat)) : Nat := es.foldl step commit

theorem others_never_change (c : Nat) (es : List (Nat × Nat)) (h : ∀ e ∈ es, e.1 ≠ 3) : run c es = c := by
  induction es generalizing c with
  | nil => rfl
  | cons e rest ih =>
    have he : e.1 ≠ 3 := h e List.mem_cons_self
    simp only [run, List.foldl_cons, step, he, ite_false] at *
    exact ih c (fun x hx => h x (List.mem_cons_of_mem _ hx))

theorem remount_sets (c c' : Nat) : run c [(3, c')] = c' := by simp [run, step]

theorem last_remount_wins (c : Nat) (es : List (Nat × Nat)) (c' : Nat) (h : ∀ e ∈ es, e.1 ≠ 3) :
    run c ((3, c') :: es) = c' := by
  simp only [run, List.foldl_cons, step, ite_true] at *
  exact others_never_change c' es h

example : run 5 [(0, 9), (1, 0), (2, 0)] = 5 := by decide
example : run 5 [(0, 9), (3, 7), (1, 0)] = 7 := by decide

end AetherVaultFormal.DriverPinned
