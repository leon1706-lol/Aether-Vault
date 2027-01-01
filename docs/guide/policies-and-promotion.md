# Policies and promotion

!!! info "AV Main"
    This guide needs AV Main (`pip install aether-vault` or `av edition --set main`).

A **policy** arms a branch with a metric condition; **promotion** merges a candidate into it only if the gate allows.

```bash
av policy set main val_loss "<" --baseline-ref "main~1"
av policy list
av promote candidate --into main        # exit 16 (policy_denied) on DENY
av promote candidate --into main --dry-run   # evaluate without merging
```

## Decision rules

The gate (`python/av_areas/evaluation/rules.py`) denies when the candidate's metric is missing or not a number, denies when the baseline has no
such metric, and otherwise applies the operator (`<`, `<=`, `>`, `>=`, `==`) against the baseline or the fixed threshold. A policy with
neither a baseline nor a threshold denies. These cases are specified in Lean and boundary-tested at the limit and one step either side.

## Other gates

| Gate | Command | Exit code |
|---|---|---|
| Freeze (global kill switch) | `av freeze on` | 18 |
| Review (approvals and open critiques) | `av review approve` | 19 |
| Budget | `av budget consume` | 17 |
| Scope / tenancy (server side) | token scopes | 20 / 22 |

See the [RSI operator guide](../agents/rsi-operator-guide.md) for the full self-improvement control plane.
