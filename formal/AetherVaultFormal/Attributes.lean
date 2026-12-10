import AetherVaultFormal.IgnoreRules

/-!
# `attributes.load_attributes` and `flags_for`

A line is `<glob> <flag> ...`; blank lines and `#` comments are skipped; only known flags are kept. For a path the
last matching line decides and its flag set replaces earlier ones (it does not merge).
-/

namespace AetherVaultFormal.Attributes

open IgnoreRules (fnMatch trim isSpace)

structure AttrRule where
  pattern : List Char
  flags : List (List Char)

def knownFlags : List (List Char) :=
  [['n', 'o', '-', 'c', 'h', 'u', 'n', 'k'], ['n', 'o', '-', 'l', 'a', 'y', 'e', 'r', '-', 's', 'p', 'l', 'i', 't'], ['c', 'h', 'u', 'n', 'k']]

/-- `str.split()`. -/
def words (l : List Char) : List (List Char) :=
  (l.foldr (fun c acc => if isSpace c then [] :: acc else match acc with | [] => [[c]] | w :: ws => (c :: w) :: ws) [[]]).filter
    (· ≠ [])

def parseLine (raw : List Char) : Option AttrRule :=
  let line := trim raw
  if line.isEmpty || line.head? == some '#' then none
  else
    match words line with
    | [] => none
    | p :: fs => some { pattern := p, flags := (fs.filter fun f => knownFlags.contains f).eraseDups }

def parse (lines : List (List Char)) : List AttrRule := lines.filterMap parseLine

/-- `flags_for`: the last matching rule's flags. -/
def flagsFor (rules : List AttrRule) (path : List Char) : List (List Char) :=
  rules.foldl (fun acc r => if fnMatch r.pattern path then r.flags else acc) []

theorem no_match_default_flags (rules : List AttrRule) (path : List Char) (h : ∀ r ∈ rules, fnMatch r.pattern path = false) :
    flagsFor rules path = [] := by
  unfold flagsFor
  induction rules with
  | nil => rfl
  | cons r rs ih =>
    simp only [List.foldl]
    have := h r (List.mem_cons_self ..)
    simp only [this, Bool.false_eq_true, ite_false]
    exact ih (fun r' hr' => h r' (List.mem_cons_of_mem _ hr'))

theorem later_line_overrides (rules : List AttrRule) (r : AttrRule) (path : List Char) (h : fnMatch r.pattern path = true) :
    flagsFor (rules ++ [r]) path = r.flags := by
  simp [flagsFor, List.foldl_append, h]

/-- A matching line with no flags clears earlier flags (it is a line that matched, not an absent one). -/
theorem empty_line_clears (rules : List AttrRule) (p : List Char) (path : List Char) (h : fnMatch p path = true) :
    flagsFor (rules ++ [⟨p, []⟩]) path = [] := later_line_overrides rules ⟨p, []⟩ path h

theorem non_matching_line_keeps_flags (rules : List AttrRule) (r : AttrRule) (path : List Char) (h : fnMatch r.pattern path = false) :
    flagsFor (rules ++ [r]) path = flagsFor rules path := by
  simp [flagsFor, List.foldl_append, h]

theorem flags_are_known (raw : List Char) (r : AttrRule) (h : parseLine raw = some r) : ∀ f ∈ r.flags, f ∈ knownFlags := by
  unfold parseLine at h
  dsimp only at h
  split_ifs at h with h1
  split at h
  · simp at h
  · simp at h
    subst h
    intro f hf
    simp [List.mem_eraseDups, List.mem_filter, List.contains_iff_mem] at hf
    exact hf.2

theorem comment_skipped : parseLine ['#', 'a'] = none := by decide
theorem blank_skipped : parseLine [' '] = none := by decide

end AetherVaultFormal.Attributes
