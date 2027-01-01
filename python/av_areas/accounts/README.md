# Accounts

Who may do what and what is paid for: the accounts on this computer (sign-in, PIN lock), plan and payment, the trial,
license keys, the owner's tools, support, protected mode, and a registry's tokens, users, roles, workspaces and sign-in
providers.

```bash
av account add --url https://av.example.com
av billing status
```

Needs a server only where the command names one; the local accounts work offline. `area.py` declares the operations,
`service/` does the work, `command/` is the command line. `av support-bundle --migration` uses the integrations area.
