import Mathlib.Data.List.Basic

/-!
# `core` gitignore engine: `_strip_ignore_trailing_spaces`, `_fn_match`, `_glob_segments_match`,
# `_parse_gitignore_lines`, `_gitignore_rule_matches`, `_is_gitignored`, `_matches_avignore`

`fnMatch` models `fnmatch` for `*` and `?` and literal characters (character classes are not modelled; the
differential cases avoid `[`). Segment matching, rule parsing and "last match wins" follow the Python line by line.
-/

namespace AetherVaultFormal.IgnoreRules

def isSpace (c : Char) : Bool := c == ' ' || c == '\t' || c == '\n' || c == '\r'
def lower (l : List Char) : List Char := l.map fun c => if 'A' ≤ c ∧ c ≤ 'Z' then Char.ofNat (c.toNat + 32) else c
def trim (l : List Char) : List Char := ((l.dropWhile isSpace).reverse.dropWhile isSpace).reverse

/-- `fnmatch` with `*` (any run, incl. empty), `?` (one character) and literals. -/
def fnMatch : List Char → List Char → Bool
  | [], n => n.isEmpty
  | '*' :: ps, n => (List.range (n.length + 1)).any fun i => fnMatch ps (n.drop i)
  | '?' :: ps, n => match n with | [] => false | _ :: ns => fnMatch ps ns
  | c :: ps, n => match n with | [] => false | d :: ns => c == d && fnMatch ps ns

def stripLoop : Nat → List Char → List Char
  | 0, l => l
  | f + 1, l => if l.getLast? == some ' ' && !(['\\', ' '].isSuffixOf l) then stripLoop f l.dropLast else l

def replaceEscSpace : List Char → List Char
  | '\\' :: ' ' :: r => ' ' :: replaceEscSpace r
  | c :: r => c :: replaceEscSpace r
  | [] => []

/-- `_strip_ignore_trailing_spaces`. -/
def stripTrailing (l : List Char) : List Char := replaceEscSpace (stripLoop l.length l)

/-- `_glob_segments_match`: `**` spans any number of segments; a trailing `**` needs at least one left. -/
def globSegs : List (List Char) → List (List Char) → Bool
  | [], path => path.isEmpty
  | h :: ps, path =>
    if h = ['*', '*'] then
      if ps.isEmpty then !path.isEmpty
      else (List.range (path.length + 1)).any fun i => globSegs ps (path.drop i)
    else match path with
      | [] => false
      | p :: rest => fnMatch h p && globSegs ps rest

structure Rule where
  pattern : List Char
  negate : Bool
  dirOnly : Bool
  anchored : Bool
  segments : List (List Char)

/-- `_parse_gitignore_lines` for one line. -/
def parseLine (raw : List Char) : Option Rule :=
  let line := stripTrailing raw
  if (trim line).isEmpty || (line.dropWhile isSpace).head? == some '#' then none
  else
    let negate := line.head? == some '!'
    let line := if negate then line.drop 1 else line
    let dirOnly := line.getLast? == some '/' && !(['\\', '/'].isSuffixOf line)
    let line := if dirOnly then line.dropLast else line
    if line.isEmpty then none
    else
      let anchored := line.dropLast.contains '/' || line.head? == some '/'
      let line := line.dropWhile (· == '/')
      if line.isEmpty then none
      else some { pattern := line, negate, dirOnly, anchored, segments := line.splitOn '/' }

def parseLines (lines : List (List Char)) : List Rule := lines.filterMap parseLine

/-- `_gitignore_rule_matches`. -/
def ruleMatches (r : Rule) (rel : List Char) (name : List Char) (isDir : Bool) : Bool :=
  if r.dirOnly && !isDir then false
  else if r.anchored then globSegs r.segments (rel.splitOn '/')
  else fnMatch r.pattern name

/-- `_is_gitignored`: the last matching rule decides. -/
def isIgnored (rules : List Rule) (rel name : List Char) (isDir : Bool) : Bool :=
  rules.foldl (fun acc r => if ruleMatches r rel name isDir then !r.negate else acc) false

def matchesAvignore (name : List Char) (patterns : List (List Char)) : Bool := patterns.any (fnMatch · name)

theorem last_match_wins (rs : List Rule) (r : Rule) (rel name : List Char) (d : Bool) :
    isIgnored (rs ++ [r]) rel name d = if ruleMatches r rel name d then !r.negate else isIgnored rs rel name d := by
  simp [isIgnored, List.foldl_append]

theorem negation_reincludes (rs : List Rule) (r : Rule) (rel name : List Char) (d : Bool) (hn : r.negate = true)
    (hm : ruleMatches r rel name d = true) : isIgnored (rs ++ [r]) rel name d = false := by
  rw [last_match_wins]; simp [hm, hn]

theorem positive_match_ignores (rs : List Rule) (r : Rule) (rel name : List Char) (d : Bool) (hn : r.negate = false)
    (hm : ruleMatches r rel name d = true) : isIgnored (rs ++ [r]) rel name d = true := by
  rw [last_match_wins]; simp [hm, hn]

theorem unmatched_rule_changes_nothing (rs : List Rule) (r : Rule) (rel name : List Char) (d : Bool)
    (hm : ruleMatches r rel name d = false) : isIgnored (rs ++ [r]) rel name d = isIgnored rs rel name d := by
  rw [last_match_wins]; simp [hm]

theorem no_rules_ignore_nothing (rel name : List Char) (d : Bool) : isIgnored [] rel name d = false := rfl

theorem dir_only_never_matches_file (r : Rule) (rel name : List Char) (h : r.dirOnly = true) :
    ruleMatches r rel name false = false := by
  simp [ruleMatches, h]

/-- Without `**`, a segment pattern matches only paths of exactly its depth: anchored rules do not match at any depth. -/
theorem anchored_only_at_root (pat path : List (List Char)) (hno : ∀ s ∈ pat, s ≠ ['*', '*'])
    (h : globSegs pat path = true) : pat.length = path.length := by
  induction pat generalizing path with
  | nil => simp [globSegs] at h; simp [h]
  | cons s ps ih =>
    have hs : s ≠ ['*', '*'] := hno s (List.mem_cons_self ..)
    cases path with
    | nil => simp [globSegs, hs] at h
    | cons p rest =>
      simp [globSegs, hs] at h
      have := ih rest (fun t ht => hno t (List.mem_cons_of_mem _ ht)) h.2
      simp [this]

theorem double_star_any_depth (dirs : List (List Char)) :
    globSegs [['*', '*'], ['x']] (dirs ++ [['x']]) = true := by
  simp only [globSegs, ite_true, List.isEmpty_cons, Bool.false_eq_true, ite_false, List.any_eq_true, List.mem_range]
  refine ⟨dirs.length, by simp; omega, ?_⟩
  simp [globSegs, fnMatch]

theorem trailing_double_star_needs_a_segment : globSegs [['a'], ['*', '*']] [['a']] = false := by
  simp [globSegs, fnMatch]

theorem comment_ignored : parseLine ['#', 'a'] = none := by decide
theorem blank_ignored : parseLine [' ', ' '] = none := by decide
theorem empty_ignored : parseLine [] = none := by decide
theorem bare_slash_ignored : parseLine ['/'] = none := by decide

theorem escaped_trailing_space_kept : stripTrailing ['a', '\\', ' '] = ['a', ' '] := by decide
theorem plain_trailing_space_dropped : stripTrailing ['a', ' ', ' '] = ['a'] := by decide

theorem fnMatch_literal : fnMatch ['a', 'b'] ['a', 'b'] = true := by decide
theorem fnMatch_star_crosses_nothing_here : fnMatch ['*', '.', 'l', 'o', 'g'] ['x', '.', 'l', 'o', 'g'] = true := by decide
theorem fnMatch_question_is_one_char : fnMatch ['?'] ['a', 'b'] = false := by decide

theorem avignore_any_pattern (name : List Char) (ps : List (List Char)) (p : List Char) (hp : p ∈ ps)
    (h : fnMatch p name = true) : matchesAvignore name ps = true := by
  simp only [matchesAvignore, List.any_eq_true]
  exact ⟨p, hp, h⟩

end AetherVaultFormal.IgnoreRules
