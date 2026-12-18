"use client";

import { useEffect, useRef, useState } from "react";
import { setUnauthorizedHandler } from "@/lib/api";
import { redeemHandoff, signInWithToken } from "@/lib/session";

interface Props {
  children: React.ReactNode;
}

// Gates the whole dashboard behind a credential when the server runs in "Protected" mode. `av webui` opens
// `#handoff=<one-time code>`: a URL fragment is never sent to a server or proxy, the code works once for 60 s, and the
// page trades it for a short-lived in-memory session plus an HttpOnly refresh cookie. The registry's own token is never
// put in a URL or stored. Opened directly, a 401 shows the manual prompt, which does the same trade.
export function TokenGate({ children }: Props) {
  const [showPrompt, setShowPrompt] = useState(false);
  const [input, setInput] = useState("");
  const [error, setError] = useState<string | null>(null);

  // Take the code out of the address bar before anything else renders. A leftover `?av_token=` from an old link is
  // dropped too, and never read.
  const handoffCode = useRef<string | null>(null);
  if (typeof window !== "undefined" && handoffCode.current === null) {
    const url = new URL(window.location.href);
    const hash = new URLSearchParams(url.hash.replace(/^#/, ""));
    handoffCode.current = hash.get("handoff") ?? "";
    let changed = false;
    if (hash.has("handoff")) {
      hash.delete("handoff");
      url.hash = hash.toString();
      changed = true;
    }
    if (url.searchParams.has("av_token")) {
      url.searchParams.delete("av_token");
      changed = true;
    }
    if (changed) window.history.replaceState({}, "", url.toString());
  }

  // Redeem after mount, then reload so every panel starts with the new session instead of racing its first fetches.
  useEffect(() => {
    const code = handoffCode.current;
    if (!code) return;
    handoffCode.current = "";
    void redeemHandoff(code).then((ok) => {
      if (ok) window.location.reload();
      else {
        setError("That sign-in link has expired. Enter the access token instead.");
        setShowPrompt(true);
      }
    });
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setError(null);
      setShowPrompt(true);
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const token = input.trim();
    if (!token) {
      setError("Enter the access token, or leave it to your administrator to provide.");
      return;
    }
    if (!(await signInWithToken(token))) {
      setError("The registry did not accept that token.");
      return;
    }
    // Every already-mounted panel has its own fetch effect; a reload is the simplest way to make them all retry.
    window.location.reload();
  }

  return (
    <>
      {children}
      {showPrompt && (
        <div
          style={{
            position: "fixed",
            inset: 0,
            background: "rgba(5,8,16,0.85)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 1000,
          }}
        >
          <form
            onSubmit={handleSubmit}
            className="card"
            style={{ width: 380, padding: 28 }}
          >
            <div className="card-title" style={{ marginBottom: 4 }}>
              This registry is protected
            </div>
            <p style={{ fontSize: 12.5, color: "var(--text-secondary)", marginBottom: 16 }}>
              Enter the access token to continue. Ask whoever manages this registry for it, or
              run <code style={{ fontSize: 11 }}>av auth status</code> if it&apos;s yours.
            </p>
            <input
              type="password"
              autoFocus
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Access token"
              style={{
                width: "100%",
                background: "var(--bg-deep)",
                border: "1px solid var(--border)",
                color: "var(--text-primary)",
                borderRadius: "var(--radius-sm)",
                padding: "8px 12px",
                fontSize: 13,
                marginBottom: 12,
              }}
            />
            {error && (
              <div className="diff-warning" style={{ marginBottom: 12 }}>
                {error}
              </div>
            )}
            <button type="submit" className="btn btn-primary" style={{ width: "100%" }}>
              Continue
            </button>
          </form>
        </div>
      )}
    </>
  );
}
