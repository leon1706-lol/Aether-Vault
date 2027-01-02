"use client";

// Confirms a sign-in started in the desktop app or `av login`: the code shown there, approved by a signed-in browser.
import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import { api, restoreSession } from "@/lib/session";
import { SignInForm } from "@/components/SignInForm";
import { Page } from "@/components/Page";
import { Panel } from "@/ui/Panel";
import { useAction, useResource } from "@/ui/useResource";
import { EmptyState } from "@/ui/States";

function Device() {
  const [code, setCode] = useState(useSearchParams().get("user_code") ?? "");
  const restored = useResource(restoreSession);
  const [signedIn, setSignedIn] = useState(false);
  const { busy, run, status } = useAction();
  const known = signedIn || restored.data === true;

  return (
    <Page title="Connect a device" bare>
      {!known ? (
        <Panel title="Sign in to confirm">
          <SignInForm onDone={() => setSignedIn(true)} />
        </Panel>
      ) : (
        <Panel title="Confirm the code">
          <p className="muted">Only continue if the app or terminal you started shows exactly this code.</p>
          <form
            className="command-form"
            onSubmit={(e) => {
              e.preventDefault();
              run(async () => {
                await api("POST", "/api/account/device/approve", { user_code: code });
                return "Approved. You can close this page.";
              });
            }}
          >
            <label className="field">
              <span>Code</span>
              <input value={code} onChange={(e) => setCode(e.target.value.toUpperCase())} />
            </label>
            <button type="submit" className="btn btn-primary" disabled={busy || !code.trim()}>Approve</button>
            {status}
          </form>
        </Panel>
      )}
    </Page>
  );
}

export default function DevicePage() {
  return (
    <Suspense fallback={<EmptyState title="Loading…" />}>
      <Device />
    </Suspense>
  );
}
