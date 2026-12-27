import Mathlib.Data.List.Basic

/-!
# Framing of the local protocols (`daemon_protocol`): a length of four bytes, then exactly that many bytes

A byte is a number below 256. A frame is never read past its length, and what follows stays for the next frame, so two
requests never get each other's answers.
-/

namespace AetherVaultFormal.DriverIpcFrame

def header (n : Nat) : List Nat := [n / 16777216 % 256, n / 65536 % 256, n / 256 % 256, n % 256]

def length (a b c d : Nat) : Nat := a * 16777216 + b * 65536 + c * 256 + d

def encode (payload : List Nat) : List Nat := header payload.length ++ payload

/-- One frame off the front, or nothing when it is too short or longer than `limit`. -/
def decode (limit : Nat) : List Nat → Option (List Nat × List Nat)
  | a :: b :: c :: d :: rest =>
    let n := length a b c d
    if n ≤ limit ∧ n ≤ rest.length then some (rest.take n, rest.drop n) else none
  | _ => none

theorem length_header (n : Nat) (h : n < 4294967296) :
    length (n / 16777216 % 256) (n / 65536 % 256) (n / 256 % 256) (n % 256) = n := by
  unfold length
  omega

theorem round_trip (limit : Nat) (payload rest : List Nat) (fits : payload.length ≤ limit) (small : payload.length < 4294967296) :
    decode limit (encode payload ++ rest) = some (payload, rest) := by
  simp only [encode, header, List.cons_append, List.nil_append, decode, length_header _ small]
  rw [ite_eq_left ⟨fits, by simp⟩]
  simp

/-- Two frames in one stream come out as the same two frames. -/
theorem two_frames_do_not_mix (limit : Nat) (a b : List Nat) (ha : a.length ≤ limit) (hb : b.length ≤ limit)
    (sa : a.length < 4294967296) (sb : b.length < 4294967296) :
    decode limit (encode a ++ encode b) = some (a, encode b) ∧ decode limit (encode b) = some (b, []) := by
  refine ⟨round_trip limit a (encode b) ha sa, ?_⟩
  simpa using round_trip limit b [] hb sb

theorem never_past_the_length (limit : Nat) (stream payload rest : List Nat) (h : decode limit stream = some (payload, rest)) :
    payload.length ≤ limit ∧ ∃ a b c d, stream = a :: b :: c :: d :: (payload ++ rest) := by
  match stream, h with
  | a :: b :: c :: d :: tail, h =>
    simp only [decode] at h
    split at h
    · rename_i ok
      simp only [Option.some.injEq, Prod.mk.injEq] at h
      refine ⟨?_, a, b, c, d, ?_⟩
      · rw [← h.1]
        simp only [List.length_take]
        omega
      · rw [← h.1, ← h.2, List.take_append_drop]
    · simp at h
  | [], h => simp [decode] at h
  | [_], h => simp [decode] at h
  | [_, _], h => simp [decode] at h
  | [_, _, _], h => simp [decode] at h

example : decode 16 (encode [1, 2]) = some ([1, 2], []) := by decide

end AetherVaultFormal.DriverIpcFrame
