import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.blocks`: checksum lists

A large object is cut into blocks of a fixed size, the last one shorter. The blocks cover the object exactly, without gap
or overlap. A block is served only if the list has an entry for it that equals the digest of the bytes that arrived, and a
list is trusted only if its own digest is the one the commit names.
-/

namespace AetherVaultFormal.DriverBlocks

/-- (offset, length) of the blocks from `off` on; `fuel` bounds the recursion. -/
def go (n B : Nat) : Nat → Nat → List (Nat × Nat)
  | _, 0 => []
  | off, f + 1 => if off < n then (off, min B (n - off)) :: go n B (off + B) f else []

def layout (n B : Nat) : List (Nat × Nat) := go n B 0 n

theorem go_sum (n B : Nat) : ∀ f off, off ≤ n → n - off ≤ f * B →
    ((go n B off f).map (·.2)).sum = n - off := by
  intro f
  induction f with
  | zero => intro off h1 h2; simp at h2; simp [go]; omega
  | succ f ih =>
    intro off h1 h2
    unfold go
    by_cases h : off < n
    · simp only [h, ite_true, List.map_cons, List.sum_cons]
      have hmin : min B (n - off) + (n - (off + B)) = n - off := by omega
      by_cases hb : off + B ≤ n
      · have := ih (off + B) hb (by rw [Nat.succ_mul] at h2; omega)
        rw [this]; omega
      · have h3 : go n B (off + B) f = [] := by
          cases f with
          | zero => rfl
          | succ f => simp [go]; omega
        rw [h3]; simp; omega
    · simp only [h, ite_false]; simp; omega

theorem layout_covers (n B : Nat) (hB : 0 < B) : ((layout n B).map (·.2)).sum = n := by
  have := go_sum n B n 0 (Nat.zero_le _) (by simpa using Nat.le_mul_of_pos_right n hB)
  unfold layout
  simpa using this

theorem go_each_le (n B : Nat) : ∀ f off, ∀ e ∈ go n B off f, e.2 ≤ B := by
  intro f
  induction f with
  | zero => intro off e he; simp [go] at he
  | succ f ih =>
    intro off e he
    unfold go at he
    split at he
    · rcases List.mem_cons.mp he with h | h
      · subst h; exact Nat.min_le_left _ _
      · exact ih _ e h
    · simp at he

theorem layout_each_le (n B : Nat) : ∀ e ∈ layout n B, e.2 ≤ B := go_each_le n B n 0

def serveOk (hashes : List Nat) (i digest : Nat) : Bool := decide (hashes[i]? = some digest)

theorem served_matches (hashes : List Nat) (i d : Nat) (h : serveOk hashes i d = true) : hashes[i]? = some d := by
  simpa [serveOk] using h

theorem unlisted_never_served (hashes : List Nat) (i d : Nat) (h : hashes.length ≤ i) : serveOk hashes i d = false := by
  simp [serveOk, List.getElem?_eq_none h]

def listOk (expected actual : Nat) : Bool := expected == actual

theorem list_trusted_only_if_named (e a : Nat) (h : listOk e a = true) : e = a := by
  simpa [listOk] using h

example : layout 10 4 = [(0, 4), (4, 4), (8, 2)] := by decide
example : layout 8 4 = [(0, 4), (4, 4)] := by decide
example : layout 0 4 = [] := by decide
example : serveOk [5, 6, 7] 1 6 = true := by decide
example : serveOk [5, 6, 7] 3 6 = false := by decide

end AetherVaultFormal.DriverBlocks
