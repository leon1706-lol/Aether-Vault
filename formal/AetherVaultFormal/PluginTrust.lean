/-!
# `av_integrations.rules.plugins.install_verdict`: a blocked plugin never installs, an unlisted one only on request
-/

namespace AetherVaultFormal.PluginTrust

inductive Verdict | install | blocked | unlisted
  deriving DecidableEq, Repr

def verdict (listed blocked allowUnlisted : Bool) : Verdict :=
  if blocked then .blocked
  else if !listed && !allowUnlisted then .unlisted
  else .install

theorem blocked_always_loses (listed allow : Bool) : verdict listed true allow ≠ .install := by
  cases listed <;> cases allow <;> decide

theorem install_needs_an_entry_or_the_flag (listed blocked allow : Bool)
    (h : verdict listed blocked allow = .install) : blocked = false ∧ (listed = true ∨ allow = true) := by
  cases listed <;> cases blocked <;> cases allow <;> simp_all [verdict]

/-- `host_allowed`: a declared name, `*.domain` for what is below it, or `*` for any host. -/
def entryAllows (entry host : String) : Bool :=
  entry == "*" || entry == host ||
    (entry.toList.take 2 == ['*', '.'] && (entry.toList.drop 1).isSuffixOf host.toList)

def hostAllowed (declared : List String) (host : String) : Bool := declared.any (entryAllows · host)

theorem nothing_declared_reaches_nothing (host : String) : hostAllowed [] host = false := rfl

theorem an_allowed_host_has_its_entry (declared : List String) (host : String)
    (h : hostAllowed declared host = true) : ∃ entry ∈ declared, entryAllows entry host = true := by
  simpa [hostAllowed, List.any_eq_true] using h

end AetherVaultFormal.PluginTrust
