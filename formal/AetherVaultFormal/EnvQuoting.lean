import Mathlib.Data.List.Basic

/-!
# `docker_runtime._quote_env_value` / `_unquote_env_value`

`quote` wraps a value in double quotes, escaping `\\` and `"`. The decoder is modelled as one left-to-right pass; the
differential test runs Python's two-pass `replace` on the same inputs.
-/

namespace AetherVaultFormal.EnvQuoting

def esc : List Char → List Char
  | [] => []
  | c :: cs => (if c = '\\' then ['\\', '\\'] else if c = '"' then ['\\', '"'] else [c]) ++ esc cs

def unesc : List Char → List Char
  | '\\' :: d :: rest => if d = '\\' ∨ d = '"' then d :: unesc rest else '\\' :: unesc (d :: rest)
  | c :: rest => c :: unesc rest
  | [] => []
termination_by l => l.length

def quote (s : List Char) : List Char := ['"'] ++ esc s ++ ['"']

/-- `_unquote_env_value` on an already-stripped value. -/
def unquote (s : List Char) : List Char :=
  match s with
  | '"' :: rest => if rest.getLast? = some '"' ∧ 1 ≤ rest.length then unesc rest.dropLast else s
  | _ => s

theorem unesc_plain (c : Char) (r : List Char) (h : c ≠ '\\') : unesc (c :: r) = c :: unesc r := by
  cases r <;> simp [unesc, h]

theorem unesc_esc_append (s t : List Char) : unesc (esc s ++ t) = s ++ unesc t := by
  induction s with
  | nil => simp [esc]
  | cons c cs ih =>
    by_cases h1 : c = '\\'
    · subst h1; simp [esc, unesc, ih]
    · by_cases h2 : c = '"'
      · subst h2; simp [esc, unesc, ih]
      · have e : esc (c :: cs) ++ t = c :: (esc cs ++ t) := by simp [esc, h1, h2]
        rw [e, unesc_plain c _ h1, ih]
        simp

theorem unesc_esc (s : List Char) : unesc (esc s) = s := by
  simpa [unesc] using unesc_esc_append s []

/-- `quote_unquote_roundtrip`. -/
theorem quote_unquote_roundtrip (s : List Char) : unquote (quote s) = s := by
  simp [quote, unquote, unesc_esc]

/-- The quoted value never gains a newline, so one `.env` line stays one line. -/
theorem quoted_has_no_bare_newline (s : List Char) (h : '
' ∉ s) : '
' ∉ quote s := by
  have : ∀ t : List Char, '
' ∉ t → '
' ∉ esc t := by
    intro t
    induction t with
    | nil => simp [esc]
    | cons c cs ih =>
      intro hn
      simp only [List.mem_cons, not_or] at hn
      have := ih (by simpa using hn.2)
      by_cases h1 : c = '\\'
      · subst h1; simp [esc, this]
      · by_cases h2 : c = '"'
        · subst h2; simp [esc, this]
        · simp [esc, h1, h2, this]
          exact fun e => hn.1 e
  simp [quote, this s h]

theorem quote_starts_and_ends_with_quote (s : List Char) : (quote s).head? = some '"' ∧ (quote s).getLast? = some '"' := by
  refine ⟨by simp [quote], ?_⟩
  have : quote s = (['"'] ++ esc s) ++ ['"'] := by simp [quote]
  rw [this, List.getLast?_append]
  simp

end AetherVaultFormal.EnvQuoting
