"use client";

import { useEffect } from "react";
import { detectEdition } from "@/lib/edition";
import { isDesktop, isLite } from "@/lib/config";

/** In AV Lite the registry screens have nothing to show: the app opens on the local Overview. */
export function EditionGate() {
  useEffect(() => {
    if (!isDesktop()) return;
    const wasLite = isLite();
    detectEdition().then((edition) => {
      if (!edition) return;
      const path = window.location.pathname.replace(/\/+$/, "");
      if (edition === "lite" && path === "/connect") window.location.replace("/");
      // The screen was already drawn for the other edition.
      else if (wasLite !== (edition === "lite")) window.location.reload();
    });
  }, []);
  return null;
}
