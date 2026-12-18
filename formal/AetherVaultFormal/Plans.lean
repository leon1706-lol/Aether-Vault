import Mathlib.Data.List.Basic
import Mathlib.Tactic.SplitIfs

/-!
# `av_server.plan_rules`: access state and effective plan

Times are whole seconds from an arbitrary origin. `accessState` is the worse of the end-date clock and the
unpaid-renewal clock; `effectivePlan` takes the first usable source by kind, then a read-only one, then free.
-/

namespace AetherVaultFormal.Plans

inductive State | active | grace | readOnly | expired
  deriving DecidableEq, Repr

inductive Kind | license | subscription | trial
  deriving DecidableEq, Repr

def State.rank : State → Nat
  | .active => 0
  | .grace => 1
  | .readOnly => 2
  | .expired => 3

def day : Nat := 86400
def readOnlyDays : Nat := 90
def paymentGraceDays : Nat := 7

def endGraceDays : Kind → Nat
  | .license => 14
  | .subscription => 0
  | .trial => 0

def stateAfter (lapse graceDays now : Nat) : State :=
  if now < lapse then .active
  else if now < lapse + graceDays * day then .grace
  else if now < lapse + (graceDays + readOnlyDays) * day then .readOnly
  else .expired

def worse (a b : State) : State := if a.rank < b.rank then b else a

structure Source where
  kind : Kind
  plan : String
  endsAt : Option Nat
  failedAt : Option Nat

def accessState (s : Source) (now : Nat) : State :=
  let byEnd := match s.endsAt with
    | none => State.active
    | some e => stateAfter e (endGraceDays s.kind) now
  let byPayment := match s.failedAt with
    | none => State.active
    | some f => stateAfter f paymentGraceDays now
  worse byEnd byPayment

structure Effective where
  plan : String
  source : String
  state : State

def kindName : Kind → String
  | .license => "license"
  | .subscription => "subscription"
  | .trial => "trial"

def ranked (sources : List Source) : List Source :=
  [Kind.license, .subscription, .trial].flatMap fun k => sources.filter fun s => decide (s.kind = k)

def usable : State → Bool
  | .active => true
  | .grace => true
  | _ => false

def effectivePlan (sources : List Source) (now : Nat) (staff : Bool) : Effective :=
  if staff then ⟨"enterprise", "platform", .active⟩
  else
    let ordered := ranked sources
    match ordered.find? (fun s => usable (accessState s now)) with
    | some s => ⟨s.plan, kindName s.kind, accessState s now⟩
    | none =>
      match ordered.find? (fun s => decide (accessState s now = .readOnly)) with
      | some s => ⟨s.plan, kindName s.kind, .readOnly⟩
      | none => ⟨"private", "free", if sources.isEmpty then .active else .expired⟩

/-- Access never comes back by waiting. -/
theorem stateAfter_monotone (lapse g a b : Nat) (h : a ≤ b) :
    (stateAfter lapse g a).rank ≤ (stateAfter lapse g b).rank := by
  unfold stateAfter
  split_ifs <;> simp [State.rank] <;> omega

theorem staff_is_always_active (sources : List Source) (now : Nat) :
    (effectivePlan sources now true).state = .active := by
  simp [effectivePlan]

theorem no_sources_is_free (now : Nat) : (effectivePlan [] now false).plan = "private" := by
  simp [effectivePlan, ranked]

end AetherVaultFormal.Plans
