import type { Metadata } from "next";
import "./globals.css";
import { TokenGate } from "@/components/TokenGate";
import { CommandPalette } from "@/components/CommandPalette";
import { EditionGate } from "@/components/EditionGate";

export const metadata: Metadata = {
  title: "Aether-Vault Dashboard",
  description:
    "High-performance ML model versioning dashboard — visualize commits, branches, and experiment metrics.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <head>
        {/* Written by the engine's entrypoint with AV_PUBLIC_URL; empty otherwise. It must run before the app. */}
        {/* eslint-disable-next-line @next/next/no-sync-scripts */}
        <script src="/av-config.js" />
      </head>
      <body>
        <TokenGate>{children}</TokenGate>
        <CommandPalette />
        <EditionGate />
      </body>
    </html>
  );
}
