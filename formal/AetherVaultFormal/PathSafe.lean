import Mathlib.Data.List.Basic

/-!
# `relpath.rel_path_problem`: an accepted repository path cannot leave the repository

A path is accepted (POSIX rules; the Windows-only extras only refuse more) when it is non-empty, at most 4096
characters, has no control character and no backslash, is not absolute or drive-qualified, has at most 64
components, every component is non-empty, not `.` or `..` and at most 255 UTF-8 bytes, and the first component is
not `.av` in any ASCII case.
-/

namespace AetherVaultFormal.PathSafe

def maxLen : Nat := 4096
def maxDepth : Nat := 64
def maxComponent : Nat := 255

def badChar (c : Char) : Bool := decide (c.toNat < 32) || c.toNat == 127

def utf8Len (c : Char) : Nat :=
  let n := c.toNat
  if n < 128 then 1 else if n < 2048 then 2 else if n < 65536 then 3 else 4

def isAlpha (c : Char) : Bool :=
  (decide (65 ≤ c.toNat) && decide (c.toNat ≤ 90)) || (decide (97 ≤ c.toNat) && decide (c.toNat ≤ 122))

def driveQualified : List Char → Bool
  | a :: ':' :: _ => isAlpha a
  | _ => false

def lowerAscii (c : Char) : Char :=
  if decide (65 ≤ c.toNat) && decide (c.toNat ≤ 90) then Char.ofNat (c.toNat + 32) else c

def componentOk (p : List Char) : Bool :=
  !p.isEmpty && !(p == ['.']) && !(p == ['.', '.']) && decide ((p.map utf8Len).sum ≤ maxComponent)

def avDir (s : List Char) : Bool :=
  match s.splitOn '/' with
  | first :: _ => first.map lowerAscii == ['.', 'a', 'v']
  | [] => false

def valid (s : List Char) : Bool :=
  !s.isEmpty && decide (s.length ≤ maxLen) && !s.any badChar && !s.contains '\\' && !(s.head? == some '/') &&
    !driveQualified s && decide ((s.splitOn '/').length ≤ maxDepth) && (s.splitOn '/').all componentOk && !avDir s

theorem accepted_nonempty (s : List Char) (h : valid s = true) : s ≠ [] := by
  intro e; subst e; simp [valid] at h

theorem accepted_short (s : List Char) (h : valid s = true) : s.length ≤ maxLen := by
  simp only [valid, Bool.and_eq_true, decide_eq_true_eq] at h
  exact h.1.1.1.1.1.1.1.2

theorem accepted_shallow (s : List Char) (h : valid s = true) : (s.splitOn '/').length ≤ maxDepth := by
  simp only [valid, Bool.and_eq_true, decide_eq_true_eq] at h
  exact h.1.1.2

theorem accepted_not_absolute (s : List Char) (h : valid s = true) : s.head? ≠ some '/' := by
  simp only [valid, Bool.and_eq_true, Bool.not_eq_true'] at h
  intro e
  have := h.1.1.1.1.2
  simp [e] at this

theorem accepted_no_backslash (s : List Char) (h : valid s = true) : ∀ c ∈ s, c ≠ '\\' := by
  simp only [valid, Bool.and_eq_true, Bool.not_eq_true'] at h
  intro c hc e
  have := h.1.1.1.1.1.2
  simp at this
  rw [e] at hc
  exact this hc

theorem accepted_no_control (s : List Char) (h : valid s = true) : ∀ c ∈ s, 32 ≤ c.toNat ∧ c.toNat ≠ 127 := by
  simp only [valid, Bool.and_eq_true, Bool.not_eq_true'] at h
  intro c hc
  have := h.1.1.1.1.1.1.2
  simp [badChar] at this
  have hc' := this c hc
  omega

theorem accepted_components_normal (s : List Char) (h : valid s = true) :
    ∀ p ∈ s.splitOn '/', p ≠ [] ∧ p ≠ ['.'] ∧ p ≠ ['.', '.'] := by
  simp only [valid, Bool.and_eq_true] at h
  intro p hp
  have := List.all_eq_true.mp h.1.2 p hp
  simp [componentOk] at this
  exact ⟨this.1.1.1, this.1.1.2, this.1.2⟩

theorem accepted_component_short (s : List Char) (h : valid s = true) :
    ∀ p ∈ s.splitOn '/', (p.map utf8Len).sum ≤ maxComponent := by
  simp only [valid, Bool.and_eq_true] at h
  intro p hp
  have := List.all_eq_true.mp h.1.2 p hp
  simp [componentOk] at this
  exact this.2

theorem accepted_not_av_dir (s : List Char) (h : valid s = true) : avDir s = false := by
  simp only [valid, Bool.and_eq_true, Bool.not_eq_true'] at h
  exact h.2

theorem empty_rejected : valid [] = false := by simp [valid]
theorem parent_rejected : valid ['a', '/', '.', '.', '/', 'b'] = false := by decide
theorem absolute_rejected : valid ['/', 'e', 't', 'c'] = false := by decide
theorem drive_rejected : valid ['C', ':', '/', 'x'] = false := by decide
theorem backslash_rejected : valid ['a', '\\', 'b'] = false := by decide
theorem av_dir_rejected : valid ['.', 'A', 'v', '/', 'c'] = false := by decide
theorem plain_accepted : valid ['m', 'o', 'd', 'e', 'l', '/', 'w', '.', 'b', 'i', 'n'] = true := by decide

end AetherVaultFormal.PathSafe
