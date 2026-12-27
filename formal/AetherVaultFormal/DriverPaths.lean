import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.names`: looking names up in an immutable tree

A mounted tree is a list of paths, each a list of components. A lookup from the operating system gives components too.
It succeeds only for a path that is in the tree, and never for one with an empty component, `.`, `..` or a component
that holds a separator, so no request can name something outside the tree. Names that differ only by case are
reported as collisions, never merged. The fold used for "differ only by case" is a parameter: the theorems hold for any.
-/

namespace AetherVaultFormal.DriverPaths

abbrev Name := List Char
abbrev Path := List Name

def dot : Name := ['.']
def dotdot : Name := ['.', '.']

/-- A component the mount accepts: not empty, not `.` or `..`, no `/`, no NUL. -/
def goodName (n : Name) : Bool :=
  !n.isEmpty && n != dot && n != dotdot && !n.contains '/' && !n.contains (Char.ofNat 0)

def goodPath (p : Path) : Bool := !p.isEmpty && p.all goodName

/-- `lookup`: the tree's own copy of the path, or nothing. -/
def lookup (tree : List Path) (p : Path) : Option Path :=
  if goodPath p then tree.find? (fun q => q == p) else none

/-- A lookup only ever returns an entry of the tree. -/
theorem lookup_in_tree (tree : List Path) (p r : Path) (h : lookup tree p = some r) : r ∈ tree := by
  unfold lookup at h
  split_ifs at h
  exact List.mem_of_find?_eq_some h

/-- A found path is the one that was asked for. -/
theorem lookup_is_request (tree : List Path) (p r : Path) (h : lookup tree p = some r) : r = p := by
  unfold lookup at h
  split_ifs at h
  have := List.find?_some h
  simpa using this

/-- A request with a bad component is never answered, whatever the tree holds. -/
theorem bad_component_refused (tree : List Path) (p : Path) (n : Name) (hn : n ∈ p) (hb : goodName n = false) :
    lookup tree p = none := by
  unfold lookup
  have : goodPath p = false := by
    simp only [goodPath, Bool.and_eq_false_iff]
    right
    simp only [List.all_eq_false]
    exact ⟨n, hn, by simpa using hb⟩
  simp [this]

theorem dotdot_refused (tree : List Path) (pre post : Path) : lookup tree (pre ++ [dotdot] ++ post) = none := by
  apply bad_component_refused tree _ dotdot (by simp) (by decide)

theorem empty_path_refused (tree : List Path) : lookup tree [] = none := by
  simp [lookup, goodPath]

/-- A path whose every component is good and which is in the tree is found. -/
theorem member_found (tree : List Path) (p : Path) (hg : goodPath p = true) (hm : p ∈ tree) : lookup tree p = some p := by
  unfold lookup
  simp only [hg, ↓reduceIte]
  have : tree.find? (fun q => q == p) ≠ none := by
    intro hn
    have := List.find?_eq_none.mp hn p hm
    simp at this
  obtain ⟨r, hr⟩ := Option.ne_none_iff_exists'.mp this
  rw [hr]
  have := List.find?_some hr
  simp at this
  rw [this]

/-! ### Case collisions -/

/-- Paths of the tree that fold to the same name, in tree order. `fold` is any name-wise mapping. -/
def collides (fold : Name → Name) (a b : Path) : Bool := a != b && a.map fold == b.map fold

def collisions (fold : Name → Name) (tree : List Path) : List (Path × Path) :=
  (tree.flatMap fun a => (tree.filter fun b => collides fold a b).map fun b => (a, b))

theorem collision_distinct (fold : Name → Name) (tree : List Path) (a b : Path) (h : (a, b) ∈ collisions fold tree) :
    a ≠ b ∧ a.map fold = b.map fold ∧ a ∈ tree ∧ b ∈ tree := by
  simp only [collisions, List.mem_flatMap, List.mem_map, List.mem_filter, collides, Bool.and_eq_true,
    bne_iff_ne, beq_iff_eq, ne_eq, Prod.mk.injEq] at h
  obtain ⟨a', ha', b', ⟨hb', hne, hf⟩, rfl, rfl⟩ := h
  exact ⟨hne, hf, ha', hb'⟩

/-- Folding never merges: two paths that differ and fold alike are both reported, so none is silently dropped. -/
theorem collision_reported (fold : Name → Name) (tree : List Path) (a b : Path) (ha : a ∈ tree) (hb : b ∈ tree)
    (hne : a ≠ b) (hf : a.map fold = b.map fold) : (a, b) ∈ collisions fold tree := by
  simp only [collisions, List.mem_flatMap, List.mem_map, List.mem_filter, collides, Bool.and_eq_true,
    bne_iff_ne, beq_iff_eq, ne_eq]
  exact ⟨a, ha, b, ⟨hb, hne, hf⟩, rfl⟩

/-- A tree with no collisions has an injective fold on its paths. -/
theorem no_collision_injective (fold : Name → Name) (tree : List Path) (h : collisions fold tree = [])
    (a b : Path) (ha : a ∈ tree) (hb : b ∈ tree) (hf : a.map fold = b.map fold) : a = b := by
  by_contra hne
  have := collision_reported fold tree a b ha hb hne hf
  rw [h] at this
  simp at this

example : goodName ['a', 'b'] = true := by decide
example : goodName ['.', '.'] = false := by decide
example : lookup [[['a'], ['b']]] [['a'], ['b']] = some [['a'], ['b']] := by decide

end AetherVaultFormal.DriverPaths
