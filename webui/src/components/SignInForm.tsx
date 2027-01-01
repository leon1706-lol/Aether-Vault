"use client";

import { useState } from "react";
import { ApiError, signIn } from "@/lib/session";
import { Field } from "@/ui/Panel";
import { message } from "@/ui/format";

/** Email or username and password; asks for the two-step code only when the server wants it. */
export function SignInForm({ onDone, accountName }: { onDone: () => void; accountName?: string }) {
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [totp, setTotp] = useState("");
  const [needsTotp, setNeedsTotp] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await signIn(login.trim(), password, totp.trim(), accountName);
      onDone();
    } catch (e) {
      if (e instanceof ApiError && e.code === "totp_required") setNeedsTotp(true);
      else setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="command-form" aria-label="Sign in">
      <Field label="Email or username" value={login} onChange={(e) => setLogin(e.target.value)} autoComplete="username" />
      <Field label="Password" type="password" value={password} onChange={(e) => setPassword(e.target.value)}
        autoComplete="current-password" />
      {needsTotp && <Field label="Two-step code" inputMode="numeric" value={totp} onChange={(e) => setTotp(e.target.value)} />}
      {error && <p role="alert" className="diff-warning">{error}</p>}
      <button type="submit" className="btn btn-primary" disabled={busy || !login || !password}>Sign in</button>
    </form>
  );
}
