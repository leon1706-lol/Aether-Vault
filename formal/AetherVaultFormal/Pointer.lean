import Mathlib.Data.List.Basic
import AetherVaultFormal.IgnoreRules

/-!
# `pointer.create_pointer` / `parse_pointer`

A pointer is four lines: `version aether-vault-pointer v1`, `hash-sha256 <64 hex>`, `size <n>`, `original-path <name>`.
`parse` needs the magic first line, a well-formed hash and a non-negative integer size, so a hand-edited pointer
cannot smuggle a path into the object lookup (`finding`, fixed: it used to accept any hash text and negative sizes).
-/

namespace AetherVaultFormal.Pointer

open IgnoreRules (isSpace trim)

structure Parsed where
  version : List Char
  hash : List Char
  size : Int
  path : Option (List Char)
  deriving DecidableEq

def isHex (c : Char) : Bool := ('0' ≤ c && c ≤ '9') || ('a' ≤ c && c ≤ 'f')

def validHash (h : List Char) : Bool := h.length == 64 && h.all isHex

/-- ASCII `int()` after trimming: an optional `-` then digits. -/
def toInt? (l : List Char) : Option Int :=
  let l := trim l
  let (neg, ds) := match l with | '-' :: r => (true, r) | _ => (false, l)
  if ds ≠ [] ∧ ds.all (fun c => '0' ≤ c ∧ c ≤ '9') then
    let n : Int := ds.foldl (fun (acc : Int) c => acc * 10 + ((c.toNat - 48 : Nat) : Int)) 0
    some (if neg then -n else n)
  else none

/-- `str.split()`: runs of non-whitespace. -/
def words (l : List Char) : List (List Char) :=
  (l.foldr (fun c acc => if isSpace c then [] :: acc else match acc with | [] => [[c]] | w :: ws => (c :: w) :: ws) [[]]).filter
    (· ≠ [])

def magic : List Char := ['v', 'e', 'r', 's', 'i', 'o', 'n', ' ', 'a', 'e', 't', 'h', 'e', 'r', '-', 'v', 'a', 'u', 'l', 't', '-', 'p', 'o', 'i', 'n', 't', 'e', 'r']
def hashKey : List Char := ['h', 'a', 's', 'h', '-', 's', 'h', 'a', '2', '5', '6']
def sizeKey : List Char := ['s', 'i', 'z', 'e']
def pathKey : List Char := ['o', 'r', 'i', 'g', 'i', 'n', 'a', 'l', '-', 'p', 'a', 't', 'h']
def versionOne : List Char := ['v', '1']

/-- `line.split(' ', 1)`: at the first space, when there is one. -/
def splitFirstSpace : List Char → Option (List Char × List Char)
  | [] => none
  | ' ' :: v => some ([], v)
  | c :: cs => (splitFirstSpace cs).map fun p => (c :: p.1, p.2)

def stripCR (l : List Char) : List Char := if l.getLast? == some '' then l.dropLast else l

structure Acc where
  hash : Option (List Char) := none
  size : Option Int := none
  path : Option (List Char) := none

/-- One body line; `none` aborts (a `size` that is not an integer). -/
def step (a : Acc) (line : List Char) : Option Acc :=
  match splitFirstSpace line with
  | none => some a
  | some (k, v) =>
    if k = hashKey then some { a with hash := some v }
    else if k = sizeKey then (match toInt? v with | none => none | some n => some { a with size := some n })
    else if k = pathKey then some { a with path := some v }
    else some a

def goLines : Acc → List (List Char) → Option Acc
  | a, [] => some a
  | a, l :: ls => match step a l with | none => none | some a' => goLines a' ls

/-- `parse_pointer` over the already-split lines. -/
def parseLines (lines : List (List Char)) : Option Parsed :=
  match lines with
  | [] => none
  | l0 :: rest =>
    if !(magic.isPrefixOf l0) then none
    else
      match goLines {} rest with
      | none => none
      | some a =>
        match a.hash, a.size with
        | some h, some n =>
          if n < 0 ∨ validHash h = false then none
          else some { version := (words l0).getLast?.getD [], hash := h, size := n, path := a.path }
        | _, _ => none

def parse (content : List Char) : Option Parsed := parseLines (((trim content).splitOn '
').map stripCR)

def render (h : List Char) (sizeText : List Char) (name : List Char) : List (List Char) :=
  [magic ++ ' ' :: versionOne, hashKey ++ ' ' :: h, sizeKey ++ ' ' :: sizeText, pathKey ++ ' ' :: name]

theorem splitFirstSpace_key (k v : List Char) (hk : ' ' ∉ k) : splitFirstSpace (k ++ ' ' :: v) = some (k, v) := by
  induction k with
  | nil => simp [splitFirstSpace]
  | cons c cs ih =>
    have hc : c ≠ ' ' := fun e => hk (by simp [e])
    have hcs : ' ' ∉ cs := fun e => hk (List.mem_cons_of_mem _ e)
    have := ih hcs
    simp [splitFirstSpace, hc, List.cons_append] at this ⊢
    exact this

theorem parsed_hash_is_valid (ls : List (List Char)) (p : Parsed) (h : parseLines ls = some p) : validHash p.hash = true := by
  unfold parseLines at h
  split at h
  · simp at h
  · split_ifs at h with h1
    split at h
    · simp at h
    · rename_i a ha
      split at h
      · split_ifs at h with h2
        simp at h
        subst h
        simp at h2
        simpa using h2.2
      · simp at h

/-- `size_nonneg`. -/
theorem parsed_size_nonneg (ls : List (List Char)) (p : Parsed) (h : parseLines ls = some p) : 0 ≤ p.size := by
  unfold parseLines at h
  split at h
  · simp at h
  · split_ifs at h with h1
    split at h
    · simp at h
    · rename_i a ha
      split at h
      · split_ifs at h with h2
        simp at h
        subst h
        simp at h2
        exact h2.1
      · simp at h

theorem non_pointer_rejected (l0 : List Char) (rest : List (List Char)) (h : magic.isPrefixOf l0 = false) :
    parseLines (l0 :: rest) = none := by
  simp [parseLines, h]

theorem empty_rejected : parseLines [] = none := rfl

/-- `rejects_missing_oid`: no `hash-sha256` line, no pointer. -/
theorem missing_hash_rejected : parseLines [magic ++ ' ' :: versionOne, sizeKey ++ ' ' :: ['5']] = none := by
  decide

theorem missing_size_rejected (h : List Char) : parseLines [magic ++ ' ' :: versionOne, hashKey ++ ' ' :: h] = none := by
  simp [parseLines, goLines, step, splitFirstSpace_key hashKey h (by decide), magic]

theorem version_of_header : (words (magic ++ ' ' :: versionOne)).getLast?.getD [] = versionOne := by decide

theorem header_has_magic : magic.isPrefixOf (magic ++ ' ' :: versionOne) = true := by
  simp [List.isPrefixOf_iff_prefix]

/-- `parse_write_roundtrip`. -/
theorem parse_write_roundtrip (h name sz : List Char) (n : Int) (hv : validHash h = true) (hn : 0 ≤ n)
    (hs : toInt? sz = some n) : parseLines (render h sz name) = some ⟨versionOne, h, n, some name⟩ := by
  have k1 : ' ' ∉ hashKey := by decide
  have k2 : ' ' ∉ sizeKey := by decide
  have k3 : ' ' ∉ pathKey := by decide
  have d12 : hashKey ≠ sizeKey := by decide
  have d13 : hashKey ≠ pathKey := by decide
  have d23 : sizeKey ≠ pathKey := by decide
  simp [parseLines, render, header_has_magic, goLines, step, splitFirstSpace_key _ _ k1, splitFirstSpace_key _ _ k2,
    splitFirstSpace_key _ _ k3, d12, d13, d23, hs, hv, hn, version_of_header, Ne.symm d12, Ne.symm d13, Ne.symm d23]

end AetherVaultFormal.Pointer
