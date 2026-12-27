/-!
# `av_driver.rules.kernelpath`: the kernel path offers only finished files, and changes no byte
-/

namespace AetherVaultFormal.DriverKernel

def offer (complete verified guarded writable : Bool) : Bool := complete && verified && guarded && !writable

def nameAccepted (part : String) : Bool :=
  part != "" && part != "." && part != ".." && !part.contains '/' && !part.contains '\x00' && part.utf8ByteSize ≤ 255

def total (parts : List String) : Nat := parts.foldl (fun n p => n + p.utf8ByteSize) (parts.length - 1)

def pathAccepted (parts : List String) : Bool :=
  !parts.isEmpty && parts.all nameAccepted && total parts ≤ 4095

def readLength (size : Nat) (offset : Int) (length : Nat) : Nat :=
  if offset < 0 then 0 else min length (size - offset.toNat)

/-- What a read returns through either path: the same slice of the one verified content. -/
def slice (content : List UInt8) (offset length : Nat) : List UInt8 := (content.drop offset).take length

def served (offered : Bool) (copy content : List UInt8) (offset length : Nat) : List UInt8 :=
  if offered then slice copy offset length else slice content offset length

theorem offered_only_finished (c v g w : Bool) (h : offer c v g w = true) : c = true ∧ v = true ∧ g = true ∧ w = false := by
  cases c <;> cases v <;> cases g <;> cases w <;> simp_all [offer]

/-- A verified copy is the content, so with or without the kernel path the bytes are the same. -/
theorem same_bytes_either_way (offered : Bool) (copy content : List UInt8) (offset length : Nat) (verified : copy = content) :
    served offered copy content offset length = slice content offset length := by
  cases offered <;> simp [served, verified]

theorem never_past_the_end (size : Nat) (offset : Int) (length : Nat) : readLength size offset length ≤ size := by
  unfold readLength
  split <;> omega

/-- An accepted path holds no name that could step out of the tree. -/
theorem no_step_out (parts : List String) (h : pathAccepted parts = true) : ".." ∉ parts ∧ "." ∉ parts ∧ "" ∉ parts := by
  have all : parts.all nameAccepted = true := by
    simp only [pathAccepted, Bool.and_eq_true] at h
    exact h.1.2
  rw [List.all_eq_true] at all
  refine ⟨fun m => ?_, fun m => ?_, fun m => ?_⟩ <;> simpa [nameAccepted] using all _ m

example : offer true true true false = true := by decide

end AetherVaultFormal.DriverKernel
