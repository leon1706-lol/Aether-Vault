# webui

Owns the Next.js App Router dashboard launched by `av webui`: commit DAG, branches,
ML metrics, storage stats, the per-layer Weight Diff heatmap, experiment Runs with an
expandable detail view, multi-project scoping, and the Protected-mode TokenGate.
Served from the engine container's standalone bundle or plainly via `npm run dev`.

- `src/app/` - router entry (`page.tsx`, `layout.tsx`, `globals.css` with the one set of design tokens). A page only
  shows a screen of an area.
- `src/areas/<area>/` - one folder per feature (`vault`, `runs`, `research`, `evaluation`, `agents`, `models`, `system`,
  `integrations`, `accounts`): its screens, `data.ts` (registry or `av` access and pure helpers) and tests. One area uses
  another only through `@/areas/<name>` and `@/areas/<name>/data`; ESLint checks it.
- `src/ui/` - parts without feature knowledge: `DataTable`, `Panel`, `Drawer`, `StatTile`, chart frame, graph canvas,
  states, `useResource`.
- `src/components/` - the shell: `AppShell`, sidebar, top bar, `CommandPalette`, sign-in, and `LocalWorkflows.tsx` for
  the actions that run `av` in the open folder. `lib/navigation.ts` is the one list of destinations (who sees what:
  desktop, AV Lite, admin).
- `src/lib/` - what everything shares: `api.ts` (the registry request with sign-in), `cli.ts`, `session.ts`, `config.ts`,
  and `i18n/` (`t()` and `en.json`).
- `src/hooks/` - `usePolling` (stops while the tab is hidden, backs off on errors), `useLocalVault`, `useClientValue`.
- `__tests__/` folders next to the code - Vitest + React Testing Library suites. Run `npm test` for the current count.
- `__benchmarks__/speed.bench.ts` - bench suite exercised by `av test --speed --webui`.
- `e2e/` - Playwright specs (`desktop.spec.ts` and `repo.spec.ts` use a fake `av` bridge; `AV_E2E_API`/`AV_E2E_WEB`
  point a local run at throwaway servers) + `seed_data.py` (pushes real commits via the real CLI).

## Commands

```bash
npm test                 # Vitest unit/component suite
npm run lint             # next lint --max-warnings 0
npm run typecheck        # tsc --noEmit
npx playwright install --with-deps chromium   # once, for E2E
npx playwright test      # E2E against a seeded live stack (docker compose up)
```

## Notes

- Protected mode: `av webui` hands the token over via a one-time `?av_token=` URL;
  TokenGate consumes it render-phase, strips it (render-phase + post-hydration safety
  net - Next patches history.replaceState and can undo a pre-hydration strip), and
  persists it to localStorage. Any other entry shows the manual prompt once.
- Runs detail is a full view swap when `?run=` is set (not just an expand-row), and
  fetches its full metrics history from the dedicated `GET /api/runs/{id}/metrics`
  endpoint (only when `summary.total_commits > summary.commits.length` - the inline
  `/summary` copy stays capped) and shows a policy-outcome badge; lineage/semantic-diff
  summary composition is still client-side from existing endpoints.
- Weight diff has shareable link state (`?tab=weight-diff&a=&b=&path=`) and an
  arbitrary two-commit compare via a hash input in `CheckpointPicker` -
  not just the 100 most recent commits. Cross-linked from `RunsPanel`'s
  "Compare weights" button.
- Commit graph draws one edge per parent from the reconstructed `parents` array
  (first-parent lane inheritance); payloads without `parents` fall back.

## Account, admin and command screens (v1.11.0)

`src/app/{account,admin,device,commands,connect}` over `src/lib/{session,cli,tauri}.ts`. Command forms come from `lib/cliManifest.json`
(`python scripts/build_cli_manifest.py`).

## Repository screen

`src/app/repo/` is the desktop app's local workflow (init to push, with no registry). It only calls
`av --output json` through the bridge; `lib/installOptions.json` holds the install commands the website also shows.
