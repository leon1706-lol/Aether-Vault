/-!
# `av_server.workload_rules`: cluster workload credentials

The credential made from a cluster token only reads, stays inside its project, and gets an object only through a commit
of that project which holds it.
-/

namespace AetherVaultFormal.DriverWorkload

inductive Kind where
  | other | ref | commit | object | info
  deriving DecidableEq

def mayExchange (issuer audience namespaceOk account : Bool) (now expires : Nat) : Bool :=
  issuer && audience && namespaceOk && account && decide (now < expires + 30)

def mayRequest (reading : Bool) (kind : Kind) (project granted inCommit : Bool) : Bool :=
  reading && (match kind with
    | .info => true
    | .ref => project
    | .commit => project
    | .object => granted && inCommit
    | .other => false)

theorem a_workload_never_writes (k : Kind) (p g i : Bool) : mayRequest false k p g i = false := by
  simp [mayRequest]

theorem unlisted_routes_are_refused (r p g i : Bool) : mayRequest r .other p g i = false := by
  cases r <;> rfl

theorem an_object_needs_a_granted_commit_that_holds_it (r p g i : Bool) (h : mayRequest r .object p g i = true) :
    r = true ∧ g = true ∧ i = true := by
  simp only [mayRequest, Bool.and_eq_true] at h
  exact ⟨h.1, h.2.1, h.2.2⟩

theorem refs_and_commits_stay_in_the_project (r p g i : Bool) (k : Kind) (hk : k = .ref ∨ k = .commit)
    (h : mayRequest r k p g i = true) : p = true := by
  rcases hk with rfl | rfl <;> simp only [mayRequest, Bool.and_eq_true] at h <;> exact h.2

theorem exchange_needs_every_check (i a n s : Bool) (now expires : Nat) (h : mayExchange i a n s now expires = true) :
    i = true ∧ a = true ∧ n = true ∧ s = true ∧ now < expires + 30 := by
  simp only [mayExchange, Bool.and_eq_true, decide_eq_true_eq] at h
  exact ⟨h.1.1.1.1, h.1.1.1.2, h.1.1.2, h.1.2, h.2⟩

example : mayRequest true .object false true true = true ∧ mayExchange true true true true 40 5 = false := by decide

end AetherVaultFormal.DriverWorkload
