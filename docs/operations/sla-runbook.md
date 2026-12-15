# SLA runbook: from a report to a resolution

The commitments themselves are the template in [Support and SLA](sla.md); this page is what a support engineer does
when a report arrives, using only shipped tooling.

## 1. Classify

| Severity | Test | First response (priority tier) |
|---|---|---|
| Sev-1 | `GET /api/ready` fails on every replica, or a restore failed | 4 hours, around the clock |
| Sev-2 | webhooks not delivering, one replica down, SSO login failing | 1 business day |
| Sev-3 | anything with a workaround | 3 business days |

## 2. Collect facts without a back-and-forth

Ask the customer to run, from any repository connected to the registry:

```bash
av support-bundle ./av-support
av --output json doctor
av --output json audit verify --anchors audit-anchors.jsonl
```

`support-bundle` writes `bundle.json` into that directory and redacts every credential-shaped key before anything touches disk. Check the bundle for the engine
version, `/api/health` and `/api/ready`, container status and the speed probe before replying.

## 3. Act by symptom

| Symptom | First move | Runbook |
|---|---|---|
| `ready` false | database or Redis unreachable | [runbooks/](runbooks/) database section |
| Commits not arriving | pending queue | `av push`; exit 13 (`unreachable_queued`) is safe, nothing is lost |
| Webhook failures | delivery ledger | `av webhooks deliveries`, then `av webhooks replay` |
| Suspected tampering | audit anchors | `av audit verify --anchors FILE`; a mismatch names the rewritten rows |
| Data loss | restore | `av admin backup verify DIR`, then `av admin backup restore` ([disaster recovery](dr.md)) |
| Leaked token | rotate | `av auth rotate`, `av token revoke ID` (revocation reaches every replica at once) |

## 4. Close

Record the severity, time to first response, cause and the fix in the incident log, and add a runbook entry when the
cause was new. Missed response targets are reported to the customer, not hidden.

## Exercised

`av support-bundle` and `av audit verify --anchors` were run against a local registry for this page; the Sev-1 data
path is the destroy-and-restore drill in [disaster recovery](dr.md).
