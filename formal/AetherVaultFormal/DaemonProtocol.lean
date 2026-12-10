import Mathlib.Data.List.Basic
import AetherVaultFormal.IgnoreRules

/-!
# `daemon_protocol` framing and `daemon_common` helpers

A frame is a 4-byte big-endian length followed by that many payload bytes; a length above 8 MiB is refused before the
payload is read. `firstSubcommand` skips the global flags (`--verbose --silent --version`, `--output V`, `--output=V`).
-/

namespace AetherVaultFormal.DaemonProtocol

def maxFrame : Nat := 8 * 1024 * 1024

def be32 (n : Nat) : List Nat := [n / 16777216 % 256, n / 65536 % 256, n / 256 % 256, n % 256]

def unbe32 : List Nat → Option Nat
  | [a, b, c, d] => some (((a * 256 + b) * 256 + c) * 256 + d)
  | _ => none

inductive Decoded
  | ok (payload : List Nat)
  | oversize
  | closed
  deriving DecidableEq

/-- `encode_frame` (an oversize payload is an error, modelled as `none`). -/
def encode (payload : List Nat) : Option (List Nat) :=
  if payload.length > maxFrame then none else some (be32 payload.length ++ payload)

/-- `decode_frame` on a byte buffer (trailing bytes after the frame are left unread). -/
def decode (buf : List Nat) : Decoded :=
  match unbe32 (buf.take 4) with
  | none => .closed
  | some n => if n > maxFrame then .oversize else if buf.length < 4 + n then .closed else .ok ((buf.drop 4).take n)

theorem be32_roundtrip (n : Nat) (h : n < 4294967296) : unbe32 (be32 n) = some n := by
  simp only [be32, unbe32, Option.some.injEq]
  omega

theorem be32_length (n : Nat) : (be32 n).length = 4 := rfl

theorem decode_be32 (n : Nat) (rest : List Nat) (hn : n ≤ maxFrame) (h : n ≤ rest.length) :
    decode (be32 n ++ rest) = .ok (rest.take n) := by
  have hlt : n < 4294967296 := by unfold maxFrame at hn; omega
  have h4 : (be32 n ++ rest).take 4 = be32 n := by simpa [be32_length] using List.take_left' (be32_length n)
  have hd : (be32 n ++ rest).drop 4 = rest := List.drop_left' (be32_length n)
  unfold decode
  rw [h4, be32_roundtrip _ hlt]
  have h1 : ¬ n > maxFrame := by omega
  have h2 : ¬ (be32 n ++ rest).length < 4 + n := by rw [List.length_append, be32_length]; omega
  simp only [h1, h2, hd, if_false]

theorem frame_roundtrip (p : List Nat) (frame : List Nat) (he : encode p = some frame) : decode frame = .ok p := by
  unfold encode at he
  split_ifs at he with h
  simp at he
  subst he
  have := decode_be32 p.length p (by omega) (Nat.le_refl _)
  simpa using this

theorem decode_rejects_short (buf : List Nat) (h : buf.length < 4) : decode buf = .closed := by
  have hn : unbe32 (buf.take 4) = none := by
    have : (buf.take 4).length ≠ 4 := by simp; omega
    unfold unbe32
    split
    · rename_i a b c d e; rw [e] at this; simp at this
    · rfl
  simp [decode, hn]

theorem length_prefix_bounded (buf p : List Nat) (h : decode buf = .ok p) : p.length ≤ maxFrame := by
  unfold decode at h
  split at h
  · simp at h
  · rename_i n hn
    split_ifs at h with h1 h2
    simp at h
    subst h
    simp only [List.length_take]
    omega

theorem truncated_payload_refused (n : Nat) (hn : n ≤ maxFrame) (rest : List Nat) (h : rest.length < n) :
    decode (be32 n ++ rest) = .closed := by
  have hlt : n < 4294967296 := by unfold maxFrame at hn; omega
  have h4 : (be32 n ++ rest).take 4 = be32 n := by simpa [be32_length] using List.take_left' (be32_length n)
  unfold decode
  rw [h4, be32_roundtrip _ hlt]
  have h1 : ¬ n > maxFrame := by omega
  have h2 : (be32 n ++ rest).length < 4 + n := by rw [List.length_append, be32_length]; omega
  simp only [h1, h2, if_false, if_true]

theorem oversize_refused (n : Nat) (hn : maxFrame < n) (hlt : n < 4294967296) (rest : List Nat) :
    decode (be32 n ++ rest) = .oversize := by
  have h4 : (be32 n ++ rest).take 4 = be32 n := by simpa [be32_length] using List.take_left' (be32_length n)
  unfold decode
  rw [h4, be32_roundtrip _ hlt]
  simp [hn]

def globalFlags : List (List Char) := [['-', '-', 'v', 'e', 'r', 'b', 'o', 's', 'e'], ['-', '-', 's', 'i', 'l', 'e', 'n', 't'], ['-', '-', 'v', 'e', 'r', 's', 'i', 'o', 'n']]
def outputOpt : List Char := ['-', '-', 'o', 'u', 't', 'p', 'u', 't']

/-- `first_subcommand`: the first token that is not one of the global options. -/
def firstSubcommand : Nat → List (List Char) → Option (List Char)
  | 0, _ => none
  | _, [] => none
  | f + 1, t :: rest =>
    if globalFlags.contains t then firstSubcommand f rest
    else if t = outputOpt then firstSubcommand f (rest.drop 1)
    else if (outputOpt ++ ['=']).isPrefixOf t then firstSubcommand f rest
    else some t

def sub (argv : List (List Char)) : Option (List Char) := firstSubcommand (argv.length + 1) argv

theorem first_subcommand_is_a_token (argv : List (List Char)) (t : List Char) (h : sub argv = some t) : t ∈ argv := by
  unfold sub at h
  generalize argv.length + 1 = f at h
  induction f generalizing argv with
  | zero => simp [firstSubcommand] at h
  | succ f ih =>
    cases argv with
    | nil => simp [firstSubcommand] at h
    | cons a rest =>
      simp only [firstSubcommand] at h
      split_ifs at h
      · exact List.mem_cons_of_mem _ (ih rest h)
      · exact List.mem_cons_of_mem _ (ih (rest.drop 1) h |> fun m => List.mem_of_mem_drop m)
      · exact List.mem_cons_of_mem _ (ih rest h)
      · simp at h; subst h; exact List.mem_cons_self ..

theorem plain_command_first (c : List Char) (rest : List (List Char)) (h1 : globalFlags.contains c = false) (h2 : c ≠ outputOpt)
    (h3 : (outputOpt ++ ['=']).isPrefixOf c = false) : sub (c :: rest) = some c := by
  have h1' : c ∉ globalFlags := by simpa [List.contains_iff_mem] using h1
  simp [sub, firstSubcommand, h1', h2, h3]

theorem empty_argv_has_no_subcommand : sub [] = none := rfl

def truthy (v : List Char) : Bool := [['1'], ['t', 'r', 'u', 'e'], ['y', 'e', 's']].contains (IgnoreRules.lower (IgnoreRules.trim v))
def falsy (v : List Char) : Bool := [['0'], ['f', 'a', 'l', 's', 'e'], ['n', 'o']].contains (IgnoreRules.lower (IgnoreRules.trim v))

theorem truthy_falsy_disjoint (v : List Char) (h : truthy v = true) : falsy v = false := by
  have key : ∀ x ∈ [['1'], ['t', 'r', 'u', 'e'], ['y', 'e', 's']], x ∉ [['0'], ['f', 'a', 'l', 's', 'e'], ['n', 'o']] := by decide
  simp only [truthy, falsy, List.contains_iff_mem, decide_eq_true_eq] at h ⊢
  simpa using key _ h

def exactEnv : List (List Char) :=
  [['N', 'O', '_', 'C', 'O', 'L', 'O', 'R'], ['F', 'O', 'R', 'C', 'E', '_', 'C', 'O', 'L', 'O', 'R'], ['H', 'O', 'M', 'E'], ['U', 'S', 'E', 'R', 'P', 'R', 'O', 'F', 'I', 'L', 'E'], ['C', 'O', 'L', 'U', 'M', 'N', 'S']]

/-- `allowlisted_env`: exact names and the `AV_` prefix, never the whole environment. -/
def allowedKey (k : List Char) : Bool := exactEnv.contains k || ['A', 'V', '_'].isPrefixOf k

def allowlist (keys : List (List Char)) : List (List Char) := keys.filter allowedKey

theorem allowlist_subset (keys : List (List Char)) : ∀ k ∈ allowlist keys, k ∈ keys := fun k hk => (List.mem_filter.mp hk).1

theorem allowlist_idempotent (keys : List (List Char)) : allowlist (allowlist keys) = allowlist keys := by
  unfold allowlist
  rw [List.filter_filter]
  simp

theorem path_never_forwarded : allowedKey ['P', 'A', 'T', 'H'] = false := by decide
theorem av_prefix_forwarded (rest : List Char) : allowedKey ('A' :: 'V' :: '_' :: rest) = true := by simp [allowedKey]

end AetherVaultFormal.DaemonProtocol
