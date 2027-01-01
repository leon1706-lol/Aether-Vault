"use client";

import { useState } from "react";
import { isDesktop, setApiBase } from "@/lib/config";
import { useClientValue } from "@/hooks/useClientValue";
import { invoke, listAccounts, type Account } from "@/lib/tauri";
import { message } from "@/ui/format";
import { useResource } from "@/ui/useResource";

/** Desktop only: the accounts on this computer, one click to change, lock, sign out or remove. */
export function AccountSwitcher({ reload = () => window.location.reload() }: { reload?: () => void }) {
  const desktop = useClientValue(isDesktop, false);
  const accounts = useResource(listAccounts, { when: desktop });
  const [open, setOpen] = useState(false);
  const [locked, setLocked] = useState<Account | null>(null);
  const [pin, setPin] = useState("");
  const [error, setError] = useState<string | null>(null);

  if (!desktop) return null;
  const list = accounts.data ?? [];
  const active = list.find((a) => a.active);

  async function act(command: string, args: Record<string, unknown>, then: () => void = accounts.reload) {
    setError(null);
    try {
      await invoke(command, args);
      then();
    } catch (e) {
      setError(message(e));
      accounts.reload();
    }
  }

  function pick(account: Account) {
    if (account.locked) {
      setLocked(account);
      setPin("");
      return;
    }
    act("account_use", { name: account.name }, () => {
      if (account.url) setApiBase(account.url);
      reload();
    });
  }

  return (
    <div className="switcher">
      <button type="button" className="btn btn-ghost" onClick={() => setOpen(!open)} aria-expanded={open}>
        {active ? `${active.name}${active.locked ? " (locked)" : ""}` : "No account"}
      </button>
      {open && (
        <div className="card switcher-menu" role="menu" aria-label="Accounts">
          {list.map((a) => (
            <div key={a.name} className="switcher-row">
              <button type="button" role="menuitem" onClick={() => pick(a)}>
                {a.active ? "● " : ""}
                {a.name}
                <small>
                  {a.kind === "private" ? "private" : a.url}
                  {a.locked ? " · locked" : ""}
                </small>
              </button>
              {a.pin && !a.locked && (
                <button type="button" onClick={() => act("account_lock", { name: a.name })}>Lock</button>
              )}
              {a.signed_in && (
                <button type="button" onClick={() => act("account_sign_out", { name: a.name })}>Sign out</button>
              )}
              <button type="button" onClick={() => act("account_remove", { name: a.name })}>Remove</button>
            </div>
          ))}
          {locked && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                act("account_unlock", { name: locked.name, pin }, () => {
                  setLocked(null);
                  pick({ ...locked, locked: false });
                });
              }}
            >
              <label className="field">
                <span>PIN of {locked.name}</span>
                <input type="password" inputMode="numeric" maxLength={4} autoFocus value={pin}
                  onChange={(e) => setPin(e.target.value)} />
              </label>
              <button type="submit" className="btn btn-primary">Unlock</button>
            </form>
          )}
          {error && <p role="alert" className="diff-warning">{error}</p>}
          <a href="/connect">Add an account</a>
          <a href="/account">Account settings</a>
        </div>
      )}
    </div>
  );
}
