"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { api, restoreSession, signOut } from "@/lib/session";
import { apiBase, isDesktop, isLite, serverApiBase } from "@/lib/config";
import { ShortcutList } from "@/components/AppShell";
import { MainUpgrade } from "@/components/MainUpgrade";
import { useClientValue } from "@/hooks/useClientValue";
import { SignInForm } from "@/components/SignInForm";
import { BackendPanel, CloudSyncPanel } from "@/areas/system";
import { DataView } from "@/ui/DataView";
import { Field, Panel } from "@/ui/Panel";
import { Page } from "@/components/Page";
import { money } from "@/ui/format";
import { useAction, useResource } from "@/ui/useResource";
import { EmptyState } from "@/ui/States";

interface Me {
  id: string;
  email: string | null;
  username: string | null;
  email_verified: boolean;
  two_step: boolean;
  platform_role: string | null;
  workspace: string;
  workspaces: { id: string; name: string; plan: string | null }[];
}

interface Billing {
  mode: string;
  plan: string | null;
  access: string | null;
  users: number | null;
  stored_bytes: number;
  storage_limit_bytes: number | null;
  subscription: null | {
    plan: string;
    status: string;
    users: number;
    monthly_cents: number;
    currency: string;
    period_end: string | null;
    ends_at: string | null;
  };
}

interface Trial {
  used: boolean;
  days_left: number | null;
  ends_at: string | null;
}

const gb = (bytes: number) => `${(bytes / 1e9).toFixed(2)} GB`;

// Shown only where nothing is sold yet; take it out when the hosted cloud opens.
const WAITLIST_URL = "https://github.com/leon1706-lol/Aether-Vault/discussions/categories/waitlist";

function CloudWaitlist() {
  const desktop = useClientValue(isDesktop, false);
  return (
    <p className="muted">
      The hosted cloud is not open yet.{" "}
      <a href={WAITLIST_URL} target="_blank" rel="noopener noreferrer">Join the waitlist</a>
      {desktop && <> ({WAITLIST_URL})</>}
    </p>
  );
}

export function PlanSection({ go }: { go: (url: string) => void }) {
  const billing = useResource(() => api<Billing>("GET", "/api/billing/status"));
  const trial = useResource(() => api<Trial>("GET", "/api/account/trial"));
  const action = useAction();
  const [plan, setPlan] = useState("team");
  const [buyer, setBuyer] = useState("private");
  const [country, setCountry] = useState("DE");
  const [company, setCompany] = useState("");
  const [consent, setConsent] = useState(false);
  const [users, setUsers] = useState("");
  const [cap, setCap] = useState("");
  const sub = billing.data?.subscription;
  const count = users ? Number(users) : undefined;

  const post = (path: string, body: unknown, done: string) =>
    action.run(async () => {
      await api("POST", path, body);
      billing.reload();
      trial.reload();
      return done;
    });

  return (
    <>
      <Panel title="Plan">
        {billing.error && <p className="muted">{billing.error}</p>}
        {billing.data && (
          <DataView
            data={{
              plan: billing.data.plan ?? "none",
              access: billing.data.access,
              users: billing.data.users,
              storage_used: gb(billing.data.stored_bytes),
              storage_included: billing.data.storage_limit_bytes ? gb(billing.data.storage_limit_bytes) : "no limit",
              ...(sub
                ? {
                    subscription: sub.status,
                    per_month: `${money(sub.monthly_cents, sub.currency)} plus VAT`,
                    renews_or_ends: (sub.ends_at ?? sub.period_end)?.slice(0, 10),
                  }
                : {}),
            }}
          />
        )}
        {trial.data?.used === false && !sub && (
          <button type="button" className="btn btn-primary" disabled={action.busy}
            onClick={() => post("/api/account/trial", {}, "Your 14-day Team trial has started.")}>
            Start the 14-day Team trial
          </button>
        )}
        {trial.data?.used && (trial.data.days_left ?? 0) > 0 && (
          <p className="note">Trial: {trial.data.days_left} days left (until {trial.data.ends_at?.slice(0, 10)}).</p>
        )}
        {action.status}
      </Panel>

      <Panel title="Billing">
        {billing.data?.mode === "off" ? (
          <>
            <p className="muted">This server does not sell anything.</p>
            <CloudWaitlist />
          </>
        ) : sub ? (
          <div className="command-form">
            <Field label="Users" type="number" min={1} value={users} onChange={(e) => setUsers(e.target.value)} />
            <div className="button-row">
              <button type="button" className="btn btn-ghost" disabled={action.busy || !count}
                onClick={() => post("/api/billing/users", { users: count }, "Users changed.")}>
                Change users
              </button>
              <button type="button" className="btn btn-ghost" disabled={action.busy}
                onClick={() => action.run(async () => go((await api<{ url: string }>("POST", "/api/billing/portal", {})).url))}>
                Payment details and invoices
              </button>
              <button type="button" className="btn btn-ghost" disabled={action.busy}
                onClick={() => post("/api/billing/cancel", {}, "Cancelled at the end of the paid month.")}>
                Cancel subscription
              </button>
            </div>
            <Field label="Most to pay for extra storage a month, in cents (empty: none)" type="number" min={0}
              value={cap} onChange={(e) => setCap(e.target.value)} />
            <button type="button" className="btn btn-ghost" disabled={action.busy}
              onClick={() => post("/api/billing/storage-limit", { cap_cents: cap ? Number(cap) : null }, "Storage limit saved.")}>
              Save storage limit
            </button>
          </div>
        ) : (
          <form
            className="command-form"
            aria-label="Upgrade"
            onSubmit={(e) => {
              e.preventDefault();
              action.run(async () => {
                const answer = await api<{ url: string }>("POST", "/api/billing/checkout", {
                  plan,
                  buyer,
                  country,
                  ...(count ? { users: count } : {}),
                  ...(buyer === "company" ? { company: { name: company } } : { withdrawal_consent: consent }),
                });
                go(answer.url);
              });
            }}
          >
            <label className="field">
              <span>Plan</span>
              <select value={plan} onChange={(e) => setPlan(e.target.value)}>
                <option value="pro">Pro</option>
                <option value="team">Team</option>
                <option value="enterprise">Enterprise</option>
              </select>
            </label>
            <label className="field">
              <span>Are you buying for a company?</span>
              <select value={buyer} onChange={(e) => setBuyer(e.target.value)}>
                <option value="private">No, for myself</option>
                <option value="company">Yes</option>
              </select>
            </label>
            <Field label="Country (two letters)" maxLength={2} value={country}
              onChange={(e) => setCountry(e.target.value.toUpperCase())} />
            <Field label="Users" type="number" min={1} value={users} onChange={(e) => setUsers(e.target.value)} />
            {buyer === "company" ? (
              <Field label="Company name" value={company} onChange={(e) => setCompany(e.target.value)} />
            ) : (
              <label className="check">
                <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
                <span>Start at once; I know my right of withdrawal ends once the service has been provided.</span>
              </label>
            )}
            <p className="muted">Prices are shown before you pay; VAT is added on top.</p>
            <button type="submit" className="btn btn-primary" disabled={action.busy}>Continue to payment</button>
          </form>
        )}
      </Panel>
    </>
  );
}

function SecuritySection() {
  const sessions = useResource(() => api<Record<string, unknown>[]>("GET", "/api/account/sessions"));
  const options = useResource(() => api<{ oauth: string[] }>("GET", "/api/account/options"));
  const action = useAction();
  return (
    <Panel title="Sign-in and sessions">
      <p className="muted">
        Ways to sign in: password{options.data?.oauth.length ? `, ${options.data.oauth.join(", ")}` : ""}. A
        company&apos;s single sign-on (SSO) is offered at sign-in for Enterprise workspaces.
      </p>
      {(sessions.data ?? []).map((s) => (
        <div key={String(s.id)} className="button-row">
          <span>
            {String(s.device || "unknown device")} · {String(s.ip ?? "")} · {String(s.last_used).slice(0, 10)}
          </span>
          {s.current ? (
            <em>this one</em>
          ) : (
            <button type="button" className="btn btn-ghost"
              onClick={() => action.run(async () => {
                await api("DELETE", `/api/account/sessions/${s.id}`);
                sessions.reload();
              })}>
              End
            </button>
          )}
        </div>
      ))}
      {action.status}
    </Panel>
  );
}

function TokensSection() {
  const tokens = useResource(() => api<{ tokens: Record<string, unknown>[] }>("GET", "/api/tokens"));
  const [name, setName] = useState("");
  const [made, setMade] = useState("");
  const action = useAction();
  return (
    <Panel title="API tokens">
      {tokens.error && <p className="muted">{tokens.error}</p>}
      {(tokens.data?.tokens ?? []).map((t) => (
        <div key={String(t.id)} className="button-row">
          <span>
            {String(t.name)} · {String(t.prefix)}… · expires {t.expires_at ? String(t.expires_at).slice(0, 10) : "never"}
            {t.revoked_at ? " · revoked" : ""}
          </span>
          {!t.revoked_at && (
            <button type="button" className="btn btn-ghost"
              onClick={() => action.run(async () => {
                await api("POST", `/api/tokens/${t.id}/revoke`, {});
                tokens.reload();
              })}>
              Revoke
            </button>
          )}
        </div>
      ))}
      <Field label="New token name" value={name} onChange={(e) => setName(e.target.value)} />
      <button type="button" className="btn btn-ghost" disabled={!name.trim() || action.busy}
        onClick={() => action.run(async () => {
          setMade((await api<{ token: string }>("POST", "/api/tokens", { name: name.trim() })).token);
          setName("");
          tokens.reload();
        })}>
        Create token
      </button>
      {made && <p role="status" className="command-line">Copy it now, it is not shown again: {made}</p>}
      {action.status}
    </Panel>
  );
}

function LicenseSection() {
  const licenses = useResource(() => api<unknown[]>("GET", "/api/licenses"));
  const [key, setKey] = useState("");
  const action = useAction();
  return (
    <Panel title="License">
      {licenses.error ? <p className="muted">{licenses.error}</p> : <DataView data={licenses.data} />}
      <Field label="License key" value={key} onChange={(e) => setKey(e.target.value)} />
      <button type="button" className="btn btn-ghost" disabled={!key.trim() || action.busy}
        onClick={() => action.run(async () => {
          await api("POST", "/api/licenses/redeem", { key: key.trim() });
          setKey("");
          licenses.reload();
          return "License added.";
        })}>
        Redeem
      </button>
      {action.status}
    </Panel>
  );
}

function SupportSection({ ticket }: { ticket: string | null }) {
  const tickets = useResource(() => api<Record<string, unknown>[]>("GET", "/api/support/tickets"));
  const [open, setOpen] = useState(ticket ?? "");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const action = useAction();
  return (
    <Panel title="Support">
      {tickets.error && <p className="muted">{tickets.error}</p>}
      {(tickets.data ?? []).map((t) => (
        <button key={String(t.id)} type="button" className="btn btn-ghost" onClick={() => setOpen(String(t.id))}>
          {String(t.subject)} · {String(t.status)}
        </button>
      ))}
      {open && <Ticket key={open} id={open} />}
      <form
        className="command-form"
        aria-label="New ticket"
        onSubmit={(e) => {
          e.preventDefault();
          action.run(async () => {
            await api("POST", "/api/support/tickets", { subject, body });
            setSubject("");
            setBody("");
            tickets.reload();
            return "Ticket sent.";
          });
        }}
      >
        <Field label="Subject" value={subject} onChange={(e) => setSubject(e.target.value)} />
        <label className="field">
          <span>What happened</span>
          <textarea rows={4} value={body} onChange={(e) => setBody(e.target.value)} />
        </label>
        <button type="submit" className="btn btn-primary" disabled={action.busy || !subject || !body}>Send</button>
      </form>
      <div className="button-row">
        <span className="muted">Let support read this workspace (read-only, logged):</span>
        {[1, 24, 72].map((hours) => (
          <button key={hours} type="button" className="btn btn-ghost"
            onClick={() => action.run(async () => {
              await api("POST", "/api/support/grant", { hours });
              return `Support can read for ${hours} h.`;
            })}>
            {hours} h
          </button>
        ))}
        <button type="button" className="btn btn-ghost"
          onClick={() => action.run(async () => {
            await api("DELETE", "/api/support/grant");
            return "Access ended.";
          })}>
          End access
        </button>
      </div>
      {action.status}
    </Panel>
  );
}

function Ticket({ id }: { id: string }) {
  const path = `/api/support/tickets/${encodeURIComponent(id)}`;
  const ticket = useResource(() => api<{ subject: string; messages: Record<string, unknown>[] }>("GET", path));
  const [text, setText] = useState("");
  const action = useAction();
  if (!ticket.data) return <p className="muted">{ticket.error ?? "Loading…"}</p>;
  return (
    <div className="command-form" aria-label="Ticket">
      <strong>{ticket.data.subject}</strong>
      {ticket.data.messages.map((m, i) => (
        <p key={i}>
          <em>{m.from_staff ? "Support" : "You"}:</em> {String(m.body)}
        </p>
      ))}
      <Field label="Reply" value={text} onChange={(e) => setText(e.target.value)} />
      <div className="button-row">
        <button type="button" className="btn btn-ghost" disabled={!text || action.busy}
          onClick={() => action.run(async () => {
            await api("POST", `${path}/reply`, { body: text });
            setText("");
            ticket.reload();
          })}>
          Send reply
        </button>
        <button type="button" className="btn btn-ghost"
          onClick={() => action.run(async () => {
            await api("POST", `${path}/close`, {});
            return "Closed.";
          })}>
          Close ticket
        </button>
      </div>
      {action.status}
    </div>
  );
}

function Account({ go }: { go: (url: string) => void }) {
  const desktop = useClientValue(isDesktop, false);
  const params = useSearchParams();
  const me = useResource(async () => {
    await restoreSession();
    return api<Me>("GET", "/api/account/me");
  });
  const action = useAction();
  const checkout = params.get("checkout");
  const asked = params.get("section");
  const lite = useClientValue(isLite, false);
  const server = useClientValue(apiBase, serverApiBase());
  const signedIn = !!me.data;
  useEffect(() => {
    if (asked) document.getElementById(asked)?.scrollIntoView?.();
  }, [asked, signedIn, lite]);

  const sections: [string, string][] = [
    ...(!lite && signedIn
      ? ([["profile", "Profile"], ["plan", "Plan & billing"], ["security", "Security"], ["tokens", "API tokens"],
          ["license", "License"], ["support", "Support"]] as [string, string][])
      : []),
    ...(lite ? [] : ([["connection", "Connection"]] as [string, string][])),
    ...(desktop && !lite ? ([["backend", "Backend"], ["cloud", "Cloud sync"]] as [string, string][]) : []),
    ["interface", "Interface"],
  ];

  return (
    <Page title="Account & Settings" nav={asked === "interface" || lite ? "settings" : "account"}>
      <nav className="tab-bar" aria-label="Settings sections">
        {sections.map(([id, name]) => <a key={id} className="tab-btn" href={`#${id}`}>{name}</a>)}
      </nav>
      {checkout && (
        <p role="status" className="note">
          {checkout === "done"
            ? "Thank you. The plan changes as soon as the payment provider confirms it."
            : "Checkout was cancelled; nothing changed."}
        </p>
      )}
      {lite ? null : !me.data ? (
        <Panel title="Sign in">
          {me.error && <p className="muted">{me.error}</p>}
          <SignInForm onDone={me.reload} />
          <a href="/connect">Change the server, or create an account with an invite code</a>
          <CloudWaitlist />
        </Panel>
      ) : (
        <>
          <div id="profile">
          <Panel title="You">
            <DataView
              data={{
                email: me.data.email,
                username: me.data.username,
                email_verified: me.data.email_verified ? "yes" : "no",
                two_step: me.data.two_step ? "on" : "off",
                role: me.data.platform_role ?? "member",
                workspace: me.data.workspaces.find((w) => w.id === me.data!.workspace)?.name ?? me.data.workspace,
              }}
            />
            {me.data.workspaces.length > 1 && (
              <div className="button-row">
                {me.data.workspaces.map((w) => (
                  <button key={w.id} type="button" className="btn btn-ghost" disabled={w.id === me.data!.workspace}
                    onClick={() => action.run(async () => {
                      await api("POST", "/api/account/workspaces/switch", { workspace: w.id });
                      me.reload();
                    })}>
                    Switch to {w.name}
                  </button>
                ))}
              </div>
            )}
            <div className="button-row">
              {me.data.platform_role && <a className="btn btn-ghost" href="/admin">Admin dashboard</a>}
              <button type="button" className="btn btn-ghost"
                onClick={() => action.run(async () => {
                  await signOut();
                  go("/account");
                })}>
                Sign out
              </button>
            </div>
            {action.status}
          </Panel>
          </div>
          <div id="plan" className="stack"><PlanSection go={go} /></div>
          <div id="security"><SecuritySection /></div>
          <div id="tokens"><TokensSection /></div>
          <div id="license"><LicenseSection /></div>
          <div id="support"><SupportSection ticket={params.get("ticket")} /></div>
        </>
      )}
      {!lite && (
        <div id="connection">
          <Panel title="Connection">
            <p>Registry: <code>{server}</code></p>
            <a href="/connect">Change or test the connection</a>
          </Panel>
        </div>
      )}
      {desktop && !lite && (
        <>
          <div id="backend">
            <Panel title="Backend">
              <BackendPanel />
            </Panel>
          </div>
          <div id="cloud">
            <Panel title="Cloud sync">
              <CloudSyncPanel />
            </Panel>
          </div>
        </>
      )}
      <div id="interface">
        <Panel title="Interface">
          <p className="muted">Keyboard shortcuts</p>
          <ShortcutList />
          {lite && <MainUpgrade />}
        </Panel>
      </div>
    </Page>
  );
}

export default function AccountPage() {
  return (
    <Suspense fallback={<EmptyState title="Loading…" />}>
      <Account go={(url) => window.location.assign(url)} />
    </Suspense>
  );
}
