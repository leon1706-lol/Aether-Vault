theorem add_zero_example (n : Nat) : n + 0 = n := by
  rfl

theorem zero_add_example (n : Nat) : 0 + n = n := by
  simp

def double (n : Nat) : Nat := n + n
