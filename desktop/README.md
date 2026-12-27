# Aether-Vault desktop app

A [Tauri 2](https://tauri.app) shell around the web UI. There is no bundled server: on first launch the app asks for
the registry URL (and an optional token), tests `/api/health`, saves the choice and opens the dashboard. It checks
GitHub Releases for updates at start-up and from **Help > Check for updates**, and installs them without asking when
**Help > Update automatically** (the switch of `av update --enable-auto-update`) is on.

At start-up it also starts the local backend (the Docker stack) when `localhost:8000` is not answering. Turn that off or
on, or start/stop the backend by hand, from the **Backend** menu, or from a terminal with `av backend autostart on|off`,
`av backend start` and `av backend stop`. Both share `~/.aether-vault/desktop.json`. Using a remote registry? Switch auto-start off.

```
desktop/
  package.json        scripts: build:web (static export of ../webui), tauri
  updater.pub         public half of the updater signing key (committed)
  src-tauri/          Rust shell, tauri.conf.json, capabilities, icons
```

## Build it

Needs Node 22 and Rust (plus WebView2 on Windows, `libwebkit2gtk-4.1-dev` on Linux).

```bash
npm ci --prefix ../webui && npm ci
export TAURI_SIGNING_PRIVATE_KEY="$PWD/.updater.key" TAURI_SIGNING_PRIVATE_KEY_PASSWORD=""
npx tauri build            # runs the web UI's static export first (`npm run build:static` in webui/)
```

Installers land in `src-tauri/target/release/bundle/`.

## Releases and updates

`release.yml` builds Windows, macOS (universal) and Linux on every `v*.*.*` tag, attaches the installers and
`latest.json` to the release, and uploads version-less copies (`Aether-Vault_x64-setup.exe`, `Aether-Vault_universal.dmg`,
`Aether-Vault_amd64.AppImage`, ...) so download links never change. Update payloads are signed with the Tauri key:
the private key is the `TAURI_SIGNING_PRIVATE_KEY` repository secret (and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`);
`.updater.key` is git-ignored and must never be committed. Losing it means installed apps can no longer update.

## Not code-signed

The installers are not signed with a Windows or Apple certificate. On Windows, SmartScreen shows "unknown publisher":
choose **More info > Run anyway**. On macOS, right-click the app and choose **Open** the first time.

## Accounts and the command bridge (v1.11.0)

`src-tauri/src/accounts.rs` reads and writes the same encrypted account store as the CLI (shared vectors in `tests/desktop_vectors.json`),
`device.rs` computes the device hashes and `bridge.rs` runs `av --output json` with an argument list, only for commands in the manifest.

## AV Lite mode

At start the app asks `av edition`. In AV Lite it opens the Overview, starts no containers and lists only
Lite commands. It does not bundle `av`: install `aether-vault-lite` or `aether-vault` with pip.

## AV Driver

The app reads `~/.aether-vault/driver/state.json` through `driver_state` and runs Driver commands through the normal bridge.
`registry.rs` stops an idle local registry when the user chose that.
