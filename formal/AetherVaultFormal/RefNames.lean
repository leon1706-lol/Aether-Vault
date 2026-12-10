import Mathlib.Data.List.Basic

/-!
# `refnames.ref_name_problem`: an accepted ref name is path-safe

A name is valid when it is non-empty, at most 200 characters, only `A-Z a-z 0-9 . _ - /`, has no empty path
component, no `..`, and no component starting with `.` or ending with `.lock`.
-/

namespace AetherVaultFormal.RefNames

def okChar (c : Char) : Bool :=
  let n := c.toNat
  (48 ≤ n && n ≤ 57) || (65 ≤ n && n ≤ 90) || (97 ≤ n && n ≤ 122) || n == 46 || n == 95 || n == 45 || n == 47

/-- `..` anywhere. -/
def hasDotDot : List Char → Bool
  | '.' :: '.' :: _ => true
  | _ :: rest => hasDotDot rest
  | [] => false

/-- `//` anywhere. -/
def hasDoubleSlash : List Char → Bool
  | '/' :: '/' :: _ => true
  | _ :: rest => hasDoubleSlash rest
  | [] => false

def componentOk (p : List Char) : Bool :=
  !(p.head? == some '.') && !(['.', 'l', 'o', 'c', 'k'].isSuffixOf p)

def valid (s : List Char) : Bool :=
  !s.isEmpty && decide (s.length ≤ 200) && s.all okChar && !(s.head? == some '/') && !(s.getLast? == some '/') &&
    !hasDoubleSlash s && !hasDotDot s && (s.splitOn '/').all componentOk

theorem accepted_nonempty (s : List Char) (h : valid s = true) : s ≠ [] := by
  intro e; subst e; simp [valid] at h

theorem accepted_short (s : List Char) (h : valid s = true) : s.length ≤ 200 := by
  simp [valid] at h; exact h.1.1.1.1.1.1.2

theorem accepted_no_dotdot (s : List Char) (h : valid s = true) : hasDotDot s = false := by
  simp [valid] at h; simpa using h.1.2

theorem accepted_chars_allowed (s : List Char) (h : valid s = true) : ∀ c ∈ s, okChar c = true := by
  simp [valid] at h; intro c hc; exact h.1.1.1.1.1.2 c hc

/-- No control characters (below 32) and no backslash: every accepted character is in the allowed set. -/
theorem accepted_no_control_chars (s : List Char) (h : valid s = true) : ∀ c ∈ s, 32 ≤ c.toNat ∧ c ≠ '\\' := by
  intro c hc
  have := accepted_chars_allowed s h c hc
  have hb : c.toNat ≠ 92 := by
    simp [okChar] at this; omega
  refine ⟨by simp [okChar] at this; omega, ?_⟩
  intro e; subst e; simp at hb

theorem accepted_no_empty_component (s : List Char) (h : valid s = true) : hasDoubleSlash s = false := by
  simp [valid] at h; simpa using h.1.1.2

theorem accepted_components_ok (s : List Char) (h : valid s = true) : ∀ p ∈ s.splitOn '/', componentOk p = true := by
  simp [valid] at h; intro p hp; exact h.2 p hp

theorem accepted_component_not_lock (s : List Char) (h : valid s = true) :
    ∀ p ∈ s.splitOn '/', ['.', 'l', 'o', 'c', 'k'].isSuffixOf p = false := by
  intro p hp
  have := accepted_components_ok s h p hp
  simp [componentOk] at this
  simpa using this.2

theorem empty_rejected : valid [] = false := by simp [valid]
theorem dotdot_rejected : valid ['a', '.', '.', 'b'] = false := by decide
theorem leading_dot_rejected : valid ['.', 'a'] = false := by decide
theorem lock_rejected : valid ['a', '.', 'l', 'o', 'c', 'k'] = false := by decide
theorem plain_accepted : valid ['m', 'a', 'i', 'n'] = true := by decide
theorem nested_accepted : valid ['f', 'e', 'a', 't', '/', 'x', '-', '1'] = true := by decide

end AetherVaultFormal.RefNames
