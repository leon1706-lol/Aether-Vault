import Mathlib.Data.List.Basic

/-!
# `av_server.authz`: authorization decisions over plain data

A route needing scope S is open to holders of `*` or S; a role's scopes are the union of its bindings and a token's own
list only narrows; a custom role never carries a scope its creator lacks; another tenant's project is refused (write:
deny, read: not found); a suspended tenant is refused.
-/

namespace AetherVaultFormal.Authorize

/-- `has_scope`: `none` or an empty list means unrestricted (anonymous mode). -/
def hasScope (scopes : Option (List String)) (required : String) : Bool :=
  let held := match scopes with
    | none => ["*"]
    | some [] => ["*"]
    | some l => l
  held.contains "*" || held.contains required

/-- Membership in `effective_scopes`: an explicit token list narrows, else the roles' scopes. -/
def effectiveMem (roleScopes : List String) (tokenScopes : Option (List String)) (s : String) : Bool :=
  match tokenScopes with
  | none => roleScopes.contains s
  | some [] => roleScopes.contains s
  | some t => t.contains s && roleScopes.contains s

def canGrant (creator : Option (List String)) (perms : List String) : Bool :=
  let held := match creator with
    | none => ["*"]
    | some [] => ["*"]
    | some l => l
  held.contains "*" || perms.all (fun p => held.contains p)

/-- `is_read_only`: the token's own list is only `read`, or the roles' scopes are; no role at all is read-only
only when `strict`. -/
def isReadOnly (granted token : List String) (strict : Bool) : Bool :=
  (!token.isEmpty && token.all (· == "read")) || (if granted.isEmpty then strict else granted.all (· == "read"))

def isWrite (m : String) : Bool := ["POST", "PUT", "PATCH", "DELETE"].contains m.toUpper

inductive Decision | allow | deny | notFound
  deriving DecidableEq

def projectDecision (caller project : Option String) (method : String) : Decision :=
  match caller, project with
  | none, _ => .allow
  | _, none => .allow
  | some a, some b => if a = b then .allow else if isWrite method then .deny else .notFound

def tenantActive (status : Option String) : Bool := (status.getD "active") == "active"

def tenantAllowed (caller : Option String) (status : Option String) : Bool :=
  match caller with
  | none => true
  | some _ => tenantActive status

def lastAdminBlocks (isAdmin : Bool) (otherActive : Nat) : Bool := isAdmin && otherActive == 0

def knownScopes : List String :=
  ["admin", "eval:write", "improver:write", "policy:write", "review", "scorer", "token:write", "user:write", "scim", "read",
   "migration:write", "hold:manage"]

/-- Permissions outside the scope vocabulary (the wildcard is not grantable by a custom role). -/
def unknownScopes (perms : List String) : List String := perms.filter (fun p => !knownScopes.contains p)

/-- Membership in `union_permissions`. -/
def unionMem (lists : List (Option (List String))) (s : String) : Bool :=
  lists.any (fun l => (l.getD []).contains s)

def builtinRoles : List (List Char) :=
  [['o','w','n','e','r'], ['a','d','m','i','n'], ['m','a','i','n','t','a','i','n','e','r'], ['t','r','a','i','n','e','r'],
   ['r','e','v','i','e','w','e','r'], ['r','e','a','d','e','r']]

def isSpace (c : Char) : Bool := c == ' ' || c == '	' || c == '
' || c == ''
def trim (l : List Char) : List Char := ((l.dropWhile isSpace).reverse.dropWhile isSpace).reverse
def lower (l : List Char) : List Char := l.map fun c => if 'A' ≤ c ∧ c ≤ 'Z' then Char.ofNat (c.toNat + 32) else c

/-- `role_name_allowed`: a custom role may not reuse a built-in name, compared trimmed and case-insensitively. -/
def nameAllowed (name : List Char) : Bool := !name.isEmpty && !(builtinRoles.contains (lower (trim name)))

theorem unknown_scope_flagged (p : String) (h : p ∉ knownScopes) : p ∈ unknownScopes [p] := by
  simp [unknownScopes, List.contains_iff_mem, h]

theorem known_never_unknown (perms : List String) (h : ∀ p ∈ perms, p ∈ knownScopes) : unknownScopes perms = [] := by
  simp only [unknownScopes, List.filter_eq_nil_iff]
  intro p hp
  simp [List.contains_iff_mem, h p hp]

theorem wildcard_not_a_known_scope : "*" ∉ knownScopes := by decide

theorem union_has_every_member (lists : List (Option (List String))) (l : Option (List String)) (s : String)
    (hl : l ∈ lists) (hs : s ∈ l.getD []) : unionMem lists s = true := by
  simp only [unionMem, List.any_eq_true, List.contains_iff_mem]
  exact ⟨l, hl, hs⟩

theorem builtin_name_rejected : nameAllowed ['a','d','m','i','n'] = false := by decide
theorem builtin_name_case_insensitive : nameAllowed ['A','d','M','I','N'] = false := by decide
theorem custom_name_allowed : nameAllowed ['l','a','b','e','l','e','r'] = true := by decide
theorem empty_name_rejected : nameAllowed [] = false := rfl

theorem wildcard_grants_everything (l : List String) (r : String) (h : "*" ∈ l) : hasScope (some l) r = true := by
  cases l with
  | nil => simp at h
  | cons x xs => simp [hasScope, List.contains_iff_mem, h]

theorem anonymous_unrestricted (r : String) : hasScope none r = true := by simp [hasScope]

theorem empty_unrestricted (r : String) : hasScope (some []) r = true := by simp [hasScope]

theorem scope_needs_membership (l : List String) (r : String) (hne : l ≠ []) (h : hasScope (some l) r = true) :
    "*" ∈ l ∨ r ∈ l := by
  cases l with
  | nil => exact absurd rfl hne
  | cons x xs => simpa [hasScope, List.contains_iff_mem] using h

/-- A token can never carry a scope that none of its roles carry. -/
theorem token_only_narrows (roles : List String) (tok : Option (List String)) (s : String)
    (h : effectiveMem roles tok s = true) : roles.contains s = true := by
  cases tok with
  | none => simpa [effectiveMem] using h
  | some t =>
    cases t with
    | nil => simpa [effectiveMem] using h
    | cons x xs => simp [effectiveMem] at h; simp [h.2]

theorem token_narrows_roles (roles t : List String) (s : String) (ht : t ≠ []) (h : effectiveMem roles (some t) s = true) :
    t.contains s = true := by
  cases t with
  | nil => exact absurd rfl ht
  | cons x xs => simp [effectiveMem] at h ⊢; exact h.1

theorem grant_subset_of_creator (held perms : List String) (h : canGrant (some held) perms = true) (hne : held ≠ [])
    (hw : "*" ∉ held) : ∀ p ∈ perms, p ∈ held := by
  cases held with
  | nil => exact absurd rfl hne
  | cons x xs =>
    simp only [canGrant, Bool.or_eq_true, List.all_eq_true, decide_eq_true_eq, List.contains_iff_mem] at h
    intro p hp
    rcases h with h | h
    · exact absurd h hw
    · exact h p hp

theorem wildcard_creator_grants_all (l : List String) (perms : List String) (h : "*" ∈ l) :
    canGrant (some l) perms = true := by
  cases l with
  | nil => simp at h
  | cons x xs => simp [canGrant, List.contains_iff_mem, h]

theorem same_tenant_allowed (t : String) (m : String) : projectDecision (some t) (some t) m = .allow := by
  simp [projectDecision]

theorem cross_tenant_write_denied (a b m : String) (hne : a ≠ b) (hw : isWrite m = true) :
    projectDecision (some a) (some b) m = .deny := by
  simp [projectDecision, hne, hw]

theorem cross_tenant_read_hidden (a b m : String) (hne : a ≠ b) (hw : isWrite m = false) :
    projectDecision (some a) (some b) m = .notFound := by
  simp [projectDecision, hne, hw]

theorem unowned_project_open (a : Option String) (m : String) : projectDecision a none m = .allow := by
  cases a <;> simp [projectDecision]

theorem suspended_tenant_denied (t s : String) (hs : s ≠ "active") : tenantAllowed (some t) (some s) = false := by
  simp [tenantAllowed, tenantActive, hs]

theorem anonymous_caller_not_tenant_checked (s : Option String) : tenantAllowed none s = true := rfl

theorem last_admin_protected : lastAdminBlocks true 0 = true := rfl

theorem not_last_admin_free (n : Nat) (h : 0 < n) : lastAdminBlocks true n = false := by
  simp [lastAdminBlocks]; omega

theorem non_admin_deletable (n : Nat) : lastAdminBlocks false n = false := rfl

/-- A token narrowed to `read` never writes, whatever its roles say. -/
theorem read_token_is_read_only (granted : List String) (strict : Bool) : isReadOnly granted ["read"] strict = true := by
  simp [isReadOnly]

/-- A role scope other than `read` keeps write access for a token without its own list. -/
theorem writer_is_not_read_only (granted : List String) (s : String) (hs : s ∈ granted) (h : s ≠ "read") (strict : Bool) :
    isReadOnly granted [] strict = false := by
  cases granted with
  | nil => simp at hs
  | cons x xs =>
    have hall : (x :: xs).all (· == "read") = false := by
      rw [List.all_eq_false]
      exact ⟨s, hs, by simpa using h⟩
    simpa [isReadOnly] using hall

end AetherVaultFormal.Authorize
