"use client";

import { needsConnect } from "@/lib/config";
import { useClientValue } from "@/hooks/useClientValue";
import { AppShell } from "@/components/AppShell";
import { t } from "@/lib/i18n";

/** A routed screen: inside the app's shell, except before the first connection and for `bare` pages. */
export function Page({ title, children, nav = "", description, actions, bare = false }: {
  title: string;
  children: React.ReactNode;
  /** Navigation id that this screen belongs to. */
  nav?: string;
  description?: string;
  actions?: React.ReactNode;
  bare?: boolean;
}) {
  // Before the first connection every link would only bounce back to the connect screen.
  const connectFirst = useClientValue<boolean | null>(needsConnect, null);
  const body = (
    <div className="screen">
      <header className="screen-head">
        <div>
          <h1>{title}</h1>
          {description && <p className="muted">{description}</p>}
          {connectFirst && <p className="muted">{t("page.connectFirst")}</p>}
        </div>
        {actions && <div className="button-row">{actions}</div>}
      </header>
      {children}
    </div>
  );
  return <AppShell active={nav} title={title} bare={bare || connectFirst}>{body}</AppShell>;
}
