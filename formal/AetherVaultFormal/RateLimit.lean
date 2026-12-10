import Mathlib.Data.List.Basic

/-!
# `av_server.rate_limit`: limit parsing and the fixed-window counter

`parse` follows `parse_limit`: off words and an empty spec disable the bucket, a non-positive count also disables it,
an unknown unit or a non-numeric count is an error. `step` is one `WindowRateLimiter.check` on whole seconds.
-/

namespace AetherVaultFormal.RateLimit

def unitTable : List (List Char × Nat) :=
  [(['s'], 1), (['s', 'e', 'c'], 1), (['s', 'e', 'c', 'o', 'n', 'd'], 1), (['m'], 60), (['m', 'i', 'n'], 60),
   (['m', 'i', 'n', 'u', 't', 'e'], 60), (['h'], 3600), (['h', 'o', 'u', 'r'], 3600)]

def unitSeconds (u : List Char) : Option Nat := (unitTable.find? (fun p => p.1 == u)).map Prod.snd

theorem unit_table_positive : ∀ p ∈ unitTable, 0 < p.2 := by decide

inductive Parsed
  | disabled
  | limit (count window : Nat)
  | invalid
  deriving DecidableEq

def isSpace (c : Char) : Bool := c == ' ' || c == '	' || c == '
' || c == ''

def trim (l : List Char) : List Char := ((l.dropWhile isSpace).reverse.dropWhile isSpace).reverse

def lower (l : List Char) : List Char := l.map fun c => if 'A' ≤ c ∧ c ≤ 'Z' then Char.ofNat (c.toNat + 32) else c

/-- ASCII `int()`: an optional `-` then one or more digits. -/
def toInt? (l : List Char) : Option Int :=
  let (neg, ds) := match l with | '-' :: r => (true, r) | _ => (false, l)
  if ds ≠ [] ∧ ds.all (fun c => '0' ≤ c ∧ c ≤ '9') then
    let n : Int := ds.foldl (fun (acc : Int) c => acc * 10 + ((c.toNat - 48 : Nat) : Int)) 0
    some (if neg then -n else n)
  else none

def offWords : List (List Char) :=
  [[], ['o', 'f', 'f'], ['d', 'i', 's', 'a', 'b', 'l', 'e', 'd'], ['n', 'o', 'n', 'e']]

def parse (spec : Option (List Char)) : Parsed :=
  match spec with
  | none => .disabled
  | some raw =>
    let cleaned := lower (trim raw)
    if cleaned ∈ offWords then .disabled
    else
      let parts := cleaned.splitOn '/'
      let countS := parts.headD []
      let unit := trim ((parts.drop 1).intersperse ['/'] |>.flatten)
      match toInt? (trim countS) with
      | none => .invalid
      | some c =>
        match unitSeconds unit with
        | none => .invalid
        | some w => if c ≤ 0 then .disabled else .limit c.toNat w

theorem none_disables : parse none = .disabled := rfl
theorem off_disables : parse (some ['o', 'f', 'f']) = .disabled := by decide
theorem ten_per_minute : parse (some ['1', '0', '/', 'm', 'i', 'n', 'u', 't', 'e']) = .limit 10 60 := by decide
theorem bad_unit_is_error : parse (some ['1', '0', '/', 'x']) = .invalid := by decide
theorem zero_count_disables : parse (some ['0', '/', 'm']) = .disabled := by decide
theorem negative_count_disables : parse (some ['-', '3', '/', 'h']) = .disabled := by decide
theorem upper_case_accepted : parse (some ['5', '/', 'S']) = .limit 5 1 := by decide

theorem unit_seconds_positive (u : List Char) (w : Nat) (h : unitSeconds u = some w) : 0 < w := by
  unfold unitSeconds at h
  cases hf : unitTable.find? (fun p => p.1 == u) with
  | none => simp [hf] at h
  | some p =>
    simp [hf] at h
    have := unit_table_positive p (List.mem_of_find?_eq_some hf)
    omega

theorem limit_is_positive (c w : Nat) (s : Option (List Char)) (h : parse s = .limit c w) : 0 < c ∧ 0 < w := by
  unfold parse at h
  cases s with
  | none => simp at h
  | some raw =>
    simp only at h
    split_ifs at h with h1
    split at h
    · simp at h
    · rename_i i hi
      split at h
      · simp at h
      · rename_i u hu
        split_ifs at h with h2
        simp at h
        obtain ⟨rfl, rfl⟩ := h
        exact ⟨by omega, unit_seconds_positive _ _ hu⟩

/-- One check: `(count, windowStart, now)` to the new `(count, windowStart)` and the retry-after, if over. -/
def step (maxRequests window : Nat) (count start now : Nat) : Nat × Nat × Option Nat :=
  let (c, s) := if now - start ≥ window then (0, now) else (count, start)
  let c' := c + 1
  (c', s, if c' > maxRequests then some (max 1 (window - (now - s))) else none)

theorem retry_is_positive (m w c s n r : Nat) (h : (step m w c s n).2.2 = some r) : 1 ≤ r := by
  unfold step at h
  simp only at h
  split_ifs at h <;> simp at h <;> omega

theorem within_limit_passes (m w c s n : Nat) (h : (if n - s ≥ w then 0 else c) + 1 ≤ m) : (step m w c s n).2.2 = none := by
  unfold step
  simp only
  split_ifs <;> simp_all <;> omega

theorem fresh_window_counts_one (m w c s n : Nat) (h : n - s ≥ w) : (step m w c s n).1 = 1 := by
  simp [step, h]

theorem first_hit_passes (w c s n : Nat) (h : n - s ≥ w) : (step 1 w c s n).2.2 = none := by
  simp [step, h]

theorem hit_increments_in_window (m w c s n : Nat) (h : n - s < w) : (step m w c s n).1 = c + 1 := by
  simp [step, Nat.not_le.mpr h]

end AetherVaultFormal.RateLimit
