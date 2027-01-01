"use client";

import { t } from "@/lib/i18n";

export function EmptyState({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="empty-state" role="status">
      <div style={{ fontWeight: 600 }}>{title}</div>
      {hint && <div style={{ color: "var(--text-muted)", marginTop: 4 }}>{hint}</div>}
    </div>
  );
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="empty-state" role="alert">
      ⚠ {message}
      {onRetry && (
        <div style={{ marginTop: 8 }}>
          <button className="btn" onClick={onRetry} style={{ fontSize: 12 }}>{t("state.retry")}</button>
        </div>
      )}
    </div>
  );
}
