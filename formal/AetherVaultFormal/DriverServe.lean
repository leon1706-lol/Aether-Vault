import Mathlib.Data.List.Basic

/-!
# `av_driver.rules.hydration`: a piece is served only after its bytes were checked

One piece of a mounted file is identified by its digest `key`. Its state is a phase plus the digest of the bytes that
currently sit in its buffer. Bytes arrive (any digest, whatever the network or a peer delivered), a check compares the
buffer's digest with `key`, and only a passed check makes the piece `ready`. Reads are served only from `ready`.
-/

namespace AetherVaultFormal.DriverServe

inductive Phase
  | missing
  | fetching
  | checking
  | ready
  | failed
  deriving DecidableEq

/-- Phase and the digest of the buffered bytes (`none`: nothing buffered). -/
structure State where
  phase : Phase
  content : Option Nat
  deriving DecidableEq

inductive Event
  | fetch
  | arrive (digest : Nat)
  | check
  | evict
  | fail
  | retry
  deriving DecidableEq

def init : State := ⟨.missing, none⟩

/-- One event. Events that make no sense in the current phase leave the state alone. -/
def step (key : Nat) (s : State) : Event → State
  | .fetch => if s.phase = .missing then ⟨.fetching, none⟩ else s
  | .arrive d => if s.phase = .fetching then ⟨.checking, some d⟩ else s
  | .check => if s.phase = .checking then (if s.content = some key then ⟨.ready, s.content⟩ else ⟨.failed, none⟩) else s
  | .evict => if s.phase = .ready then ⟨.missing, none⟩ else s
  | .fail => if s.phase = .fetching ∨ s.phase = .checking then ⟨.failed, none⟩ else s
  | .retry => if s.phase = .failed then ⟨.missing, none⟩ else s

def run (key : Nat) : State → List Event → State
  | s, [] => s
  | s, e :: es => run key (step key s e) es

/-- Reads are served from `ready` only. -/
def canServe (s : State) : Bool := decide (s.phase = .ready)

/-- The invariant behind everything: a ready piece holds exactly the bytes named by its key. -/
def Inv (key : Nat) (s : State) : Prop := s.phase = .ready → s.content = some key

theorem init_inv (key : Nat) : Inv key init := by simp [Inv, init]

theorem step_inv (key : Nat) (s : State) (e : Event) (h : Inv key s) : Inv key (step key s e) := by
  unfold Inv at *
  cases e <;> simp only [step] <;> split_ifs <;> simp_all

theorem run_inv (key : Nat) (s : State) (es : List Event) (h : Inv key s) : Inv key (run key s es) := by
  induction es generalizing s with
  | nil => exact h
  | cons e es ih => exact ih _ (step_inv key s e h)

/-- Whatever arrives and whatever the order of events: if a read is served, the buffer holds the key's bytes. -/
theorem served_implies_verified (key : Nat) (es : List Event) (h : canServe (run key init es) = true) :
    (run key init es).content = some key := by
  have := run_inv key init es (init_inv key)
  simp [canServe] at h
  exact this h

/-- A failed check never reaches ready: the next phase is failed and the buffer is dropped. -/
theorem bad_bytes_fail (key d : Nat) (s : State) (hp : s.phase = .checking) (hc : s.content = some d) (hne : d ≠ key) :
    step key s .check = ⟨.failed, none⟩ := by
  simp [step, hp, hc, hne]

theorem good_bytes_ready (key : Nat) (s : State) (hp : s.phase = .checking) (hc : s.content = some key) :
    step key s .check = ⟨.ready, some key⟩ := by
  simp [step, hp, hc]

/-- The only way into `ready` is a check that passed. -/
theorem ready_needs_check (key : Nat) (s : State) (e : Event) (h : (step key s e).phase = .ready) (hs : s.phase ≠ .ready) :
    e = .check ∧ s.phase = .checking ∧ s.content = some key := by
  cases e <;> simp only [step] at h <;> split_ifs at h <;> simp_all

/-- Digests are never mixed: bytes of another digest cannot be served for this key, in any order of events. -/
theorem other_digest_never_served (key d : Nat) (hne : d ≠ key) (es : List Event) :
    ¬ ((run key init es).phase = .ready ∧ (run key init es).content = some d) := by
  intro ⟨hr, hc⟩
  have := run_inv key init es (init_inv key) hr
  rw [hc] at this
  simp at this
  exact hne this

/-- A failed piece must be retried before it can be fetched again; it never serves. -/
theorem failed_never_serves (s : State) (h : s.phase = .failed) : canServe s = false := by
  simp [canServe, h]

example : run 7 init [.fetch, .arrive 7, .check] = ⟨.ready, some 7⟩ := by decide
example : run 7 init [.fetch, .arrive 8, .check] = ⟨.failed, none⟩ := by decide

end AetherVaultFormal.DriverServe
