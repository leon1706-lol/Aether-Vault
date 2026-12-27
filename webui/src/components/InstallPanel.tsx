"use client";

import install from "@/lib/installOptions.json";

/** The ways to install the `av` command, the same list the website shows. */
export function InstallPanel() {
  return (
    <div aria-label="Install av">
      <ul>
        {[...install.options, ...install.addons].map((option) => (
          <li key={option.id}>
            <strong>{option.label}</strong>
            {(option as { recommended?: boolean }).recommended && " (recommended)"}: <code>{option.command}</code>{" "}
            <button type="button" className="btn btn-ghost" aria-label={`Copy ${option.label} command`}
              onClick={() => navigator.clipboard?.writeText(option.command)}>
              Copy
            </button>
            <div className="muted">{option.note}</div>
          </li>
        ))}
      </ul>
      <p className="muted">Then start the app again.</p>
    </div>
  );
}
