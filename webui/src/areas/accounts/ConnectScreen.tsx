"use client";

// First-start screen: how this computer uses Aether-Vault. Also "Connection" afterwards.
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { apiBase, isDesktop, serverApiBase, setApiBase, setOnboarded } from "@/lib/config";
import { useClientValue } from "@/hooks/useClientValue";
import { api, signIn, signInWithToken } from "@/lib/session";
import { invoke } from "@/lib/tauri";
import { SignInForm } from "@/components/SignInForm";
import { Field, Panel } from "@/ui/Panel";
import { Page } from "@/components/Page";
import { useAction } from "@/ui/useResource";

const MODES = [
  ["registry", "Connect to a registry", "Use a server you or your team runs, with or without an access token."],
  ["signin", "Sign in", "Use your account on a server that has accounts."],
  ["join", "Join a Cooperation", "Create an account with an invite code from your group."],
  ["private", "Private", "Work only on this computer. No server, no email."],
] as const;

type Mode = (typeof MODES)[number][0];

async function health(base: string): Promise<void> {
  const res = await fetch(`${base}/api/health`).catch((e) => {
    throw new Error(`Could not reach ${base}: ${e instanceof Error ? e.message : String(e)}`);
  });
  if (!res.ok) throw new Error(`Could not reach ${base}: the registry answered HTTP ${res.status}`);
}

export default function ConnectPage() {
  const [mode, setMode] = useState<Mode>("registry");
  const [url, setUrl] = useState(serverApiBase());
  useEffect(() => setUrl(apiBase()), []);
  const [token, setToken] = useState("");
  const [name, setName] = useState("");
  const [join, setJoin] = useState({ username: "", password: "", code: "" });
  const [pin, setPin] = useState("");
  const [stay, setStay] = useState(true);
  const [account, setAccount] = useState<string | null>(null);
  const { busy, run, status } = useAction();
  const router = useRouter();
  const desktop = useClientValue(isDesktop, false);
  const modes = desktop ? MODES : MODES.filter(([id]) => id !== "private");
  const base = url.trim().replace(/\/+$/, "");

  function done() {
    setOnboarded();
    router.push("/");
  }

  /** Accounts on this computer get the PIN step; a browser session has none. */
  function next(accountName: string) {
    if (desktop) setAccount(accountName);
    else done();
  }

  async function connect(event: React.FormEvent) {
    event.preventDefault();
    await run(async () => {
      await health(base);
      setApiBase(base);
      if (token.trim() && !(await signInWithToken(token.trim()))) throw new Error("The registry did not accept that token.");
      done();
    });
  }

  function test() {
    return run(async () => {
      await health(base);
      return `${base} answered.`;
    });
  }

  async function createPrivate(event: React.FormEvent) {
    event.preventDefault();
    await run(async () => {
      await invoke("account_add", { name: name.trim(), kind: "private" });
      next(name.trim());
    });
  }

  async function joinGroup(event: React.FormEvent) {
    event.preventDefault();
    await run(async () => {
      await health(base);
      setApiBase(base);
      const body = { username: join.username.trim(), password: join.password, code: join.code.trim() };
      await api("POST", "/api/account/signup", body);
      await signIn(body.username, body.password, "", body.username);
      next(body.username);
    });
  }

  async function savePin(event: React.FormEvent) {
    event.preventDefault();
    await run(async () => {
      await invoke("account_set_pin", { name: account, pin, stay });
      done();
    });
  }

  if (account) {
    return (
      <Page title="Protect this account" nav="settings">
        <Panel title={`PIN for ${account}`}>
          <p className="muted">
            Four digits lock the account on this computer. They protect against casual use, not against someone who
            copies your files.
          </p>
          <form onSubmit={savePin} className="command-form" aria-label="PIN">
            <Field label="PIN" type="password" inputMode="numeric" maxLength={4} value={pin}
              onChange={(e) => setPin(e.target.value)} />
            <label className="check">
              <input type="checkbox" checked={stay} onChange={(e) => setStay(e.target.checked)} />
              <span>Stay signed in</span>
              <small>Otherwise the PIN is asked for every time.</small>
            </label>
            <div className="button-row">
              <button type="submit" className="btn btn-primary" disabled={busy || !/^\d{4}$/.test(pin)}>Set PIN</button>
              <button type="button" className="btn btn-ghost" onClick={done}>Skip</button>
            </div>
            {status}
          </form>
        </Panel>
      </Page>
    );
  }

  const address = (
    <Field label="Registry URL" value={url} onChange={(e) => setUrl(e.target.value)} />
  );

  return (
    <Page title="Connect" nav="settings">
      <div className="tab-bar" role="tablist">
        {modes.map(([id, label]) => (
          <button key={id} type="button" role="tab" aria-selected={mode === id}
            className={`tab-btn${mode === id ? " active" : ""}`} onClick={() => setMode(id)}>
            {label}
          </button>
        ))}
      </div>
      <Panel title={MODES.find(([id]) => id === mode)![1]}>
        <p className="muted">{MODES.find(([id]) => id === mode)![2]}</p>
        {mode === "registry" && (
          <form onSubmit={connect} className="command-form" aria-label="Registry">
            {address}
            <Field label="Access token (optional)" type="password" value={token} onChange={(e) => setToken(e.target.value)} />
            <div className="button-row">
              <button type="submit" className="btn btn-primary" disabled={busy}>{busy ? "Testing…" : "Test and connect"}</button>
              <button type="button" className="btn btn-ghost" disabled={busy} onClick={test}>Test connection</button>
            </div>
          </form>
        )}
        {mode === "signin" && (
          <>
            {address}
            <button type="button" className="btn btn-ghost" onClick={() => run(async () => {
              await health(base);
              setApiBase(base);
              return `Using ${base}.`;
            })}>
              Use this server
            </button>
            <SignInForm onDone={() => next(name.trim() || "account")} accountName={name.trim() || "account"} />
            {desktop && <Field label="Name on this computer" value={name} placeholder="account"
              onChange={(e) => setName(e.target.value)} />}
          </>
        )}
        {mode === "join" && (
          <form onSubmit={joinGroup} className="command-form" aria-label="Join">
            {address}
            <Field label="Invite code" value={join.code} onChange={(e) => setJoin({ ...join, code: e.target.value })} />
            <Field label="Username" value={join.username} onChange={(e) => setJoin({ ...join, username: e.target.value })} />
            <Field label="Password (10 characters or more)" type="password" value={join.password}
              onChange={(e) => setJoin({ ...join, password: e.target.value })} />
            <button type="submit" className="btn btn-primary"
              disabled={busy || !join.code || !join.username || join.password.length < 10}>Join</button>
          </form>
        )}
        {mode === "private" && (
          <form onSubmit={createPrivate} className="command-form" aria-label="Private">
            <Field label="Name on this computer" value={name} onChange={(e) => setName(e.target.value)} />
            <button type="submit" className="btn btn-primary" disabled={busy || !name.trim()}>Continue</button>
          </form>
        )}
        {status}
      </Panel>
    </Page>
  );
}
