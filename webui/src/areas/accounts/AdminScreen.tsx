"use client";

// The owner's dashboard. The server refuses every call without the platform role, whatever this page shows.
import { Suspense, useState } from "react";
import { api, restoreSession } from "@/lib/session";
import { DataView } from "@/ui/DataView";
import { Field, Panel } from "@/ui/Panel";
import { Page } from "@/components/Page";
import { money } from "@/ui/format";
import { useAction, useResource } from "@/ui/useResource";
import { EmptyState } from "@/ui/States";

type Row = Record<string, unknown>;

const TABS = ["Overview", "Customers", "Workspaces", "Prices", "Trials and licenses", "Discounts", "Tickets", "Staff", "Audit", "Driver"] as const;
type Tab = (typeof TABS)[number];

function Loaded({ path, render }: { path: string; render?: (data: never, reload: () => void) => React.ReactNode }) {
  const state = useResource(() => api<unknown>("GET", path));
  if (state.error) return <p role="alert" className="diff-warning">{state.error}</p>;
  if (state.data === null) return <p className="muted">Loading…</p>;
  return <>{render ? render(state.data as never, state.reload) : <DataView data={state.data} />}</>;
}

function Act({ label, work, after, confirmText }: {
  label: string;
  work: () => Promise<unknown>;
  after?: () => void;
  confirmText?: string;
}) {
  const action = useAction();
  return (
    <>
      <button type="button" className="btn btn-ghost" disabled={action.busy}
        onClick={() => {
          if (confirmText && !window.confirm(confirmText)) return;
          action.run(async () => {
            await work();
            after?.();
            return `${label}: done.`;
          });
        }}>
        {label}
      </button>
      {action.status}
    </>
  );
}

function Overview() {
  return (
    <>
      <Panel title="Health">
        <Loaded path="/api/platform/health" />
      </Panel>
      <Panel title="Revenue">
        <Loaded path="/api/platform/revenue"
          render={(data: { subscriptions: number; past_due: number; monthly_cents: Record<string, number>; by_plan: Row }) => (
            <DataView data={{
              subscriptions: data.subscriptions,
              past_due: data.past_due,
              per_month: Object.entries(data.monthly_cents).map(([c, v]) => money(v, c)).join(", ") || "nothing yet",
              by_plan: data.by_plan,
            }} />
          )} />
      </Panel>
    </>
  );
}

function Customer({ id, changed }: { id: string; changed: () => void }) {
  const path = `/api/platform/accounts/${encodeURIComponent(id)}`;
  return (
    <Loaded path={path}
      render={(data: Row, reload) => (
        <div aria-label="Customer">
          <DataView data={data} />
          <div className="button-row">
            <Act label={data.suspended ? "Restore" : "Suspend"}
              work={() => api("POST", `${path}/suspend`, { suspended: !data.suspended })}
              after={() => { reload(); changed(); }} />
            <Act label="Delete account" confirmText="Delete this account for good?"
              work={() => api("DELETE", path)} after={changed} />
          </div>
        </div>
      )} />
  );
}

function Customers() {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState("");
  const [round, setRound] = useState(0);
  return (
    <Panel title="Customers">
      <form className="button-row" onSubmit={(e) => { e.preventDefault(); setQuery(search); setOpen(""); }}>
        <input aria-label="Search customers" value={search} placeholder="Email, name or id"
          onChange={(e) => setSearch(e.target.value)} />
        <button type="submit" className="btn btn-ghost">Search</button>
      </form>
      <Loaded key={`${query}-${round}`} path={`/api/platform/accounts?q=${encodeURIComponent(query)}`}
        render={(data: { total: number; accounts: Row[] }) => (
          <>
            <p className="muted">{data.total} account(s)</p>
            {data.accounts.map((a) => (
              <button key={String(a.id)} type="button" className="btn btn-ghost" onClick={() => setOpen(String(a.id))}>
                {String(a.email ?? a.username ?? a.id)}
                {a.suspended ? " · suspended" : ""}
              </button>
            ))}
          </>
        )} />
      {open && <Customer key={open} id={open} changed={() => setRound((n) => n + 1)} />}
    </Panel>
  );
}

function Workspaces() {
  const [workspace, setWorkspace] = useState("");
  const [plan, setPlan] = useState("team");
  const [days, setDays] = useState("30");
  const [users, setUsers] = useState("5");
  const [content, setContent] = useState(false);
  const id = encodeURIComponent(workspace.trim());
  return (
    <>
      <Panel title="Workspaces">
        <Loaded path="/api/platform/workspaces" />
      </Panel>
      <Panel title="Give a plan without payment">
        <Field label="Workspace id" value={workspace} onChange={(e) => { setWorkspace(e.target.value); setContent(false); }} />
        <Field label="Plan" value={plan} onChange={(e) => setPlan(e.target.value)} />
        <Field label="Days" type="number" value={days} onChange={(e) => setDays(e.target.value)} />
        <Field label="Users" type="number" value={users} onChange={(e) => setUsers(e.target.value)} />
        <div className="button-row">
          <Act label="Grant plan"
            work={() => api("PUT", `/api/platform/workspaces/${id}/plan`, { plan, days: Number(days), users: Number(users) })} />
          <button type="button" className="btn btn-ghost" disabled={!workspace.trim()} onClick={() => setContent(true)}>
            View content (needs the customer&apos;s permission)
          </button>
        </div>
        {content && <Loaded key={id} path={`/api/platform/workspaces/${id}/content`} />}
      </Panel>
    </>
  );
}

function Prices() {
  const [target, setTarget] = useState("enterprise");
  const [field, setField] = useState("base");
  const [value, setValue] = useState("");
  const [by, setBy] = useState("");
  const [preview, setPreview] = useState<unknown>(null);
  const [round, setRound] = useState(0);
  const action = useAction();
  const request = by
    ? { adjust: [target], by }
    : { set: target, values: { [field]: Number(value) } };
  const ready = by.trim() !== "" || value.trim() !== "";

  return (
    <>
      <Panel title="Prices">
        <Loaded key={round} path="/api/platform/prices"
          render={(data: { currency: string; plans: Record<string, Row>; discounts: Row; not_accepted: Row[] }) => (
            <>
              <DataView data={Object.entries(data.plans).map(([name, p]) => ({
                plan: name,
                base: p.base,
                per_user: p.per_user,
                included_users: p.included_users,
                max_users: p.max_users,
                storage_gb: p.storage_gb,
                storage_per_user_gb: p.storage_per_user_gb,
              }))} />
              <p className="muted">Amounts are in cents. Waiting for private customers to accept: {data.not_accepted.length}</p>
            </>
          )} />
      </Panel>
      <Panel title="Change a price">
        <Field label="Plan, discount:NAME or service:NAME" value={target} onChange={(e) => setTarget(e.target.value)} />
        <Field label="Field" value={field} onChange={(e) => setField(e.target.value)} />
        <Field label="New value (euros for money, as on the command line)" value={value} onChange={(e) => setValue(e.target.value)} />
        <Field label="Or adjust by (+10% or -2)" value={by} onChange={(e) => setBy(e.target.value)} />
        <div className="button-row">
          <button type="button" className="btn btn-ghost" disabled={!ready || action.busy}
            onClick={() => action.run(async () => setPreview(await api("POST", "/api/platform/prices/preview", request)))}>
            Preview
          </button>
          <Act label="Apply" confirmText="Change the price for new and existing customers?"
            work={() => api("POST", "/api/platform/prices", request)}
            after={() => { setPreview(null); setRound((n) => n + 1); }} />
          <Act label="Undo last change" work={() => api("POST", "/api/platform/prices/undo", {})}
            after={() => setRound((n) => n + 1)} />
        </div>
        {action.status}
        {preview !== null && <DataView data={preview} />}
      </Panel>
    </>
  );
}

function TrialsAndLicenses() {
  return (
    <>
      <Panel title="Trials">
        <Loaded path="/api/platform/trials"
          render={(rows: Row[], reload) => (
            <>
              <DataView data={rows} />
              <div className="button-row">
                {rows.map((t) => (
                  <Act key={String(t.id)} label={`Reset ${String(t.workspace)}`}
                    work={() => api("POST", `/api/platform/trials/${t.id}/reset`, {})} after={reload} />
                ))}
              </div>
            </>
          )} />
      </Panel>
      <Panel title="Licenses">
        <Loaded path="/api/platform/licenses" />
      </Panel>
    </>
  );
}

function Discounts() {
  const [workspace, setWorkspace] = useState("");
  const [program, setProgram] = useState("startup");
  const [round, setRound] = useState(0);
  return (
    <Panel title="Discounts">
      <Loaded key={round} path="/api/platform/discounts"
        render={(rows: Row[], reload) => (
          <>
            <DataView data={rows} />
            <div className="button-row">
              {rows.map((d) => (
                <Act key={String(d.id)} label={`Remove ${String(d.program)}`}
                  work={() => api("DELETE", `/api/platform/discounts/${d.id}`)} after={reload} />
              ))}
            </div>
          </>
        )} />
      <Field label="Workspace id" value={workspace} onChange={(e) => setWorkspace(e.target.value)} />
      <Field label="Program" value={program} onChange={(e) => setProgram(e.target.value)} />
      <Act label="Approve discount" work={() => api("POST", "/api/platform/discounts", { workspace, program })}
        after={() => setRound((n) => n + 1)} />
    </Panel>
  );
}

function Tickets() {
  const [open, setOpen] = useState("");
  const [text, setText] = useState("");
  const [round, setRound] = useState(0);
  const path = `/api/platform/tickets/${encodeURIComponent(open)}`;
  return (
    <Panel title="Tickets">
      <Loaded key={round} path="/api/platform/tickets"
        render={(rows: Row[]) => (
          <>
            {rows.length === 0 && <p className="muted">No tickets.</p>}
            {rows.map((t) => (
              <button key={String(t.id)} type="button" className="btn btn-ghost" onClick={() => setOpen(String(t.id))}>
                {String(t.subject)} · {String(t.status)} · due {String(t.due_at ?? "–").slice(0, 10)}
              </button>
            ))}
          </>
        )} />
      {open && (
        <>
          <Loaded key={`${open}-${round}`} path={path} />
          <Field label="Answer" value={text} onChange={(e) => setText(e.target.value)} />
          <Act label="Send answer" work={() => api("POST", `${path}/reply`, { body: text })}
            after={() => { setText(""); setRound((n) => n + 1); }} />
        </>
      )}
    </Panel>
  );
}

function Staff() {
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("developer");
  const [round, setRound] = useState(0);
  const reload = () => setRound((n) => n + 1);
  return (
    <Panel title="Admins and developers">
      <Loaded key={round} path="/api/platform/staff" />
      <Field label="Email" value={email} onChange={(e) => setEmail(e.target.value)} />
      <label className="field">
        <span>Role</span>
        <select value={role} onChange={(e) => setRole(e.target.value)}>
          <option>developer</option>
          <option>admin</option>
        </select>
      </label>
      <div className="button-row">
        <Act label="Give role" work={() => api("POST", "/api/platform/staff", { email, role })} after={reload} />
        <Act label="Take role away" confirmText={`Remove the role of ${email}?`}
          work={() => api("POST", "/api/platform/staff/revoke", { email })} after={reload} />
      </div>
    </Panel>
  );
}

// AV Driver's central settings of the signed-in workspace (`av driver workload`); mounts are listed only where the company records them.
function Driver() {
  return (
    <>
      <Panel title="Workload profiles">
        <Loaded path="/api/driver/profiles" />
      </Panel>
      <Panel title="Active mounts">
        <Loaded path="/api/driver/mounts" />
      </Panel>
    </>
  );
}

const PANELS: Record<Tab, () => React.ReactNode> = {
  Overview: () => <Overview />,
  Customers: () => <Customers />,
  Workspaces: () => <Workspaces />,
  Prices: () => <Prices />,
  "Trials and licenses": () => <TrialsAndLicenses />,
  Discounts: () => <Discounts />,
  Tickets: () => <Tickets />,
  Staff: () => <Staff />,
  Driver: () => <Driver />,
  Audit: () => (
    <Panel title="Audit">
      <Loaded path="/api/platform/audit" />
    </Panel>
  ),
};

function Admin() {
  const me = useResource(async () => {
    await restoreSession();
    return api<{ platform_role: string | null }>("GET", "/api/account/me");
  });
  const [tab, setTab] = useState<Tab>("Overview");

  if (!me.data?.platform_role) {
    return (
      <Page title="Admin" nav="admin">
        <Panel title="Not available">
          <p className="muted">
            {me.data ? "This account has no admin or developer role." : me.error ?? "Checking who you are…"}
          </p>
          <a href="/account">Sign in</a>
        </Panel>
      </Page>
    );
  }

  return (
    <Page title="Admin" nav="admin">
      <div className="tab-bar" role="tablist">
        {TABS.map((name) => (
          <button key={name} type="button" role="tab" aria-selected={tab === name}
            className={`tab-btn${tab === name ? " active" : ""}`} onClick={() => setTab(name)}>
            {name}
          </button>
        ))}
      </div>
      {PANELS[tab]()}
    </Page>
  );
}

export default function AdminPage() {
  return (
    <Suspense fallback={<EmptyState title="Loading…" />}>
      <Admin />
    </Suspense>
  );
}
