"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { apiBase, setApiBase } from "@/lib/config";
import { setStoredApiToken } from "@/lib/api";
import { ErrorState } from "@/components/States";

// First-launch screen of the desktop app: where the registry is, and an optional token.
export default function ConnectPage() {
  const [url, setUrl] = useState(apiBase());
  const [token, setToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const router = useRouter();

  async function connect(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const base = url.trim().replace(/\/+$/, "");
    try {
      const res = await fetch(`${base}/api/health`);
      if (!res.ok) throw new Error(`the registry answered HTTP ${res.status}`);
    } catch (e) {
      setError(`Could not reach ${base}: ${e instanceof Error ? e.message : String(e)}`);
      setBusy(false);
      return;
    }
    setApiBase(base);
    if (token.trim()) setStoredApiToken(token.trim());
    router.push("/");
  }

  return (
    <main style={{ maxWidth: 480, margin: "10vh auto", padding: 24 }}>
      <h1>Connect to a registry</h1>
      <form onSubmit={connect} style={{ display: "grid", gap: 12 }}>
        <label>
          Registry URL
          <input value={url} onChange={(e) => setUrl(e.target.value)} style={{ width: "100%" }} />
        </label>
        <label>
          Access token (optional)
          <input type="password" value={token} onChange={(e) => setToken(e.target.value)} style={{ width: "100%" }} />
        </label>
        {error && <ErrorState message={error} />}
        <button className="btn" type="submit" disabled={busy}>{busy ? "Testing…" : "Test and connect"}</button>
      </form>
    </main>
  );
}
