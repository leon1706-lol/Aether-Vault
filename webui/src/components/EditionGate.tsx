"use client";

import { useEffect } from "react";
import { detectEdition } from "@/lib/edition";
import { isDesktop } from "@/lib/config";

/** In AV Lite the registry screens have nothing to show: the app opens on the Repository screen instead. */
export function EditionGate() {
  useEffect(() => {
    if (!isDesktop()) return;
    detectEdition().then((edition) => {
      const path = window.location.pathname.replace(/\/+$/, "");
      if (edition === "lite" && (path === "" || path === "/connect")) window.location.replace("/repo");
    });
  }, []);
  return null;
}
