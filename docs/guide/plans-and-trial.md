# Plans and the trial

!!! info "AV Main"
    This guide needs AV Main (`pip install aether-vault` or `av edition --set main`).

The plans and their prices are on the [pricing page](../pricing.md). Limits apply to a workspace that has a plan; a self-hosted
workspace without one is unrestricted.

## The 14-day Team trial

```bash
av trial start
av trial status
```

- Up to five users and 25 GB in total, without payment data.
- One trial per verified account and per computer. The computer is recognised by keyed hashes of its machine id and network
  address; the raw values never leave it (`av device id` shows the hashes).
- Reminder mails arrive on day 10 and 13.

## When a plan ends

The workspace becomes **read-only**: reading, export, deleting, billing and support keep working; writes are refused. `av push`
exits with code **23** and keeps everything queued, so it is sent after an upgrade. A failed payment gives 7 days of grace
first, an expired license 14. After 90 days read-only, cloud data is deleted, with mails 30, 7 and 1 day before.

## Billing

```bash
av billing status
av billing upgrade team --users 4 --country DE --company "Example GmbH"
av billing users 5
av billing storage-limit 20
av billing portal
av billing cancel
```

A company sees net prices plus VAT; a private person sees the final price and confirms the withdrawal notice. The plan changes
when the payment provider confirms it, not on the return page. An upgrade applies at once, a downgrade or cancellation at the
end of the paid month.
