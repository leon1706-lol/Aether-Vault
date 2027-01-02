"use client";

import { useEffect } from "react";
import { t } from "@/lib/i18n";

/** Everything about the selected row; Escape or the button closes it. */
export function Drawer({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <aside className="card detail-panel" aria-label={title}>
      <div className="section-header">
        <h2 className="card-title">{title}</h2>
        <button type="button" className="icon-btn" aria-label={t("drawer.close")} onClick={onClose}>✕</button>
      </div>
      {children}
    </aside>
  );
}
