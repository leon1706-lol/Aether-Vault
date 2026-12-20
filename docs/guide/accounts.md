# Accounts and the PIN lock

Available in AV Lite and AV Main.

One computer can hold several accounts, for example one for work and two private ones. They are stored in
`~/.aether-vault/accounts.json`, readable by your user only.

| Kind | Where it lives |
|---|---|
| Private | Only on this computer: a name, a PIN, optionally a registry address and token |
| Cooperation | On a self-hosted server, in its default workspace; no email needed |
| Pro, Team, Enterprise | On the cloud: one account, one or more workspaces |

```bash
av account create home                       # private, local only
av account add --url https://registry.example.com   # sign in through the browser
av account list
av account use work                          # add --here to tie it to this repository
av account pin                               # set or change the four-digit PIN
av account stay-signed-in off                # ask for the PIN again each time
av account lock
av account unlock
av account remove work
```

`av login` without `--provider` starts the same browser sign-in. A company's single sign-on keeps using `av login --provider ID`.

## What the PIN lock does

The lock blocks access to the server only. `av commit` still saves locally and queues the upload with the reason
`account_locked`; `av push` and `av fetch` from the server exit with code **24**. After `av account unlock` the queue is sent.
An unlock lasts 15 minutes. Five wrong PINs make you wait (60 seconds, doubling); ten delete the stored sign-in, and you sign
in again. Project files are not encrypted with the PIN, so nothing is lost.

**The PIN protects against casual use, not against someone who copies your files.** There are only 10,000 combinations.

## A Cooperation (free, three people)

On your own server, the first account is the owner. The owner creates a join code on the Account screen of the desktop or web
app; the other two choose **Join a Cooperation** on first start, or sign up with the code. The server needs `AV_ACCOUNTS=1`
and `AV_REQUIRE_AUTH=1`.

## Email, password and two-step codes

Paid plans need a verified email for the trial, checkout, license redemption and cloud sync, nowhere else. Passwords are
10 to 128 characters. Two-step codes are optional for customers and required for admins and developers in the cloud.
You can list and end sessions, export your data and delete your account on the Account screen (deletion takes effect after 14
days).
