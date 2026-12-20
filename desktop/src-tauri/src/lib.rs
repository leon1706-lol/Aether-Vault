mod accounts;
mod bridge;
mod device;
mod services;

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::Command;
use std::time::Duration;
use tauri::menu::{CheckMenuItemBuilder, MenuBuilder, MenuItemBuilder, SubmenuBuilder};
use tauri::{AppHandle, Manager};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons};
use tauri_plugin_updater::UpdaterExt;

/// Looks for a newer release on GitHub. `interactive` also reports "up to date" and errors, for the menu item;
/// the silent start-up check says nothing unless there is something to install.
async fn check_for_update(app: AppHandle, interactive: bool) {
    let updater = match app.updater() {
        Ok(updater) => updater,
        Err(err) => {
            if interactive {
                app.dialog().message(format!("Update check unavailable: {err}")).show(|_| {});
            }
            return;
        }
    };
    match updater.check().await {
        Ok(Some(update)) => {
            let version = update.version.clone();
            let agreed = app
                .dialog()
                .message(format!("Aether-Vault {version} is available. Install it and restart?"))
                .buttons(MessageDialogButtons::OkCancelCustom("Install and restart".into(), "Later".into()))
                .blocking_show();
            if agreed && update.download_and_install(|_, _| {}, || {}).await.is_ok() {
                app.restart();
            }
        }
        Ok(None) => {
            if interactive {
                app.dialog().message("Aether-Vault is up to date.").show(|_| {});
            }
        }
        Err(err) => {
            if interactive {
                app.dialog().message(format!("Update check failed: {err}")).show(|_| {});
            }
        }
    }
}

const CONTAINERS: [&str; 3] = ["aether-vault-db", "aether-vault-redis", "aether-vault-engine"];

/// `~/.aether-vault/desktop.json`: the same file `av backend autostart` writes, so the menu and the CLI agree.
fn settings_path() -> Option<PathBuf> {
    let home = std::env::var_os("USERPROFILE").or_else(|| std::env::var_os("HOME"))?;
    Some(PathBuf::from(home).join(".aether-vault").join("desktop.json"))
}

fn stored_autostart() -> Option<bool> {
    settings_path()
        .and_then(|path| std::fs::read_to_string(path).ok())
        .and_then(|text| serde_json::from_str::<serde_json::Value>(&text).ok())
        .and_then(|value| value.get("autostart_backend").and_then(|flag| flag.as_bool()))
}

/// Whether `av --output json edition` answered AV Lite. An older or missing `av` counts as AV Main.
fn says_lite(envelope: &str) -> bool {
    serde_json::from_str::<serde_json::Value>(envelope.trim())
        .map(|value| value["data"]["edition"] == "lite")
        .unwrap_or(false)
}

fn lite_edition() -> bool {
    let empty = std::collections::BTreeMap::new();
    let argv = ["edition".to_string()];
    bridge::run("av", &argv, None, &empty)["stdout"].as_str().is_some_and(says_lite)
}

/// A stored choice wins; without one AV Lite starts no containers, AV Main does.
fn should_autostart(stored: Option<bool>, lite: impl FnOnce() -> bool) -> bool {
    stored.unwrap_or_else(|| !lite())
}

fn autostart_enabled() -> bool {
    should_autostart(stored_autostart(), lite_edition)
}

fn set_autostart(enabled: bool) {
    let Some(path) = settings_path() else { return };
    let mut value = std::fs::read_to_string(&path)
        .ok()
        .and_then(|text| serde_json::from_str::<serde_json::Value>(&text).ok())
        .filter(|value| value.is_object())
        .unwrap_or_else(|| serde_json::json!({}));
    value["autostart_backend"] = serde_json::Value::Bool(enabled);
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let _ = std::fs::write(path, serde_json::to_string_pretty(&value).unwrap_or_default());
}

/// True when the local registry answers `/api/health` (plain HTTP on localhost:8000, no extra crates needed).
fn backend_running() -> bool {
    let addr: SocketAddr = ([127, 0, 0, 1], 8000).into();
    let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_secs(2)) else { return false };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(3)));
    if stream.write_all(b"GET /api/health HTTP/1.0\r\nHost: localhost\r\n\r\n").is_err() {
        return false;
    }
    let mut head = [0u8; 16];
    stream.read_exact(&mut head).is_ok() && head.starts_with(b"HTTP/1.") && head[9..12] == *b"200"
}

pub(crate) fn output_of(program: &str, args: &[&str]) -> Option<String> {
    let mut command = Command::new(program);
    command.args(args);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000);
    }
    let out = command.output().ok()?;
    out.status.success().then(|| String::from_utf8_lossy(&out.stdout).into_owned())
}

/// Reads the auto-start choice, or stores a new one.
#[tauri::command]
async fn backend_autostart(value: Option<bool>) -> bool {
    if let Some(enabled) = value {
        set_autostart(enabled);
    }
    autostart_enabled()
}

fn run_hidden(program: &str, args: &[&str]) -> bool {
    let mut command = Command::new(program);
    command.args(args);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000);
    }
    command.output().map(|out| out.status.success()).unwrap_or(false)
}

/// Starts the backend: `av backend start` when the CLI is installed, otherwise the existing Docker containers.
fn start_backend() -> bool {
    if backend_running() {
        return true;
    }
    if !run_hidden("av", &["backend", "start"]) {
        let mut args = vec!["start"];
        args.extend(CONTAINERS);
        run_hidden("docker", &args);
    }
    (0..30).any(|_| {
        std::thread::sleep(Duration::from_secs(2));
        backend_running()
    })
}

fn stop_backend() -> bool {
    if run_hidden("av", &["backend", "stop"]) {
        return true;
    }
    let mut args = vec!["stop"];
    args.extend(CONTAINERS);
    run_hidden("docker", &args)
}

/// Opens a web address in the default browser. Only plain http(s) addresses, never run through a shell.
#[tauri::command]
fn open_external(url: String) -> Result<(), String> {
    if !is_web_url(&url) {
        return Err("only http and https addresses can be opened".into());
    }
    let mut command = if cfg!(target_os = "windows") {
        Command::new("explorer.exe")
    } else if cfg!(target_os = "macos") {
        Command::new("open")
    } else {
        Command::new("xdg-open")
    };
    command.arg(&url).spawn().map(|_| ()).map_err(|e| e.to_string())
}

fn is_web_url(url: &str) -> bool {
    (url.starts_with("http://") || url.starts_with("https://")) && !url.chars().any(|c| c.is_control() || c == ' ')
}

#[cfg(test)]
mod open_external_tests {
    use super::is_web_url;

    #[test]
    fn only_plain_web_addresses_pass() {
        assert!(is_web_url("http://localhost:8000/docs"));
        assert!(is_web_url("https://example.org/a?b=c"));
        for refused in ["file:///c:/windows", "javascript:alert(1)", "http://a b", "http://a\nb", "", "calc.exe"] {
            assert!(!is_web_url(refused), "{refused}");
        }
    }
}

pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .invoke_handler(tauri::generate_handler![
            services::service_status, services::service_set, backend_autostart, bridge::av_run,
            device::device_hashes, accounts::account_list, accounts::account_add, accounts::account_use,
            accounts::account_remove, accounts::account_sign_out, accounts::account_lock, accounts::account_unlock,
            accounts::account_set_pin, accounts::account_token, open_external
        ])
        .setup(|app| {
            let check = MenuItemBuilder::with_id("check-update", "Check for updates").build(app)?;
            let help = SubmenuBuilder::new(app, "Help").item(&check).build()?;
            let connect = MenuItemBuilder::with_id("connection", "Connection…").build(app)?;
            let accounts = MenuItemBuilder::with_id("account", "Accounts…").build(app)?;
            let view = SubmenuBuilder::new(app, "Account").item(&accounts).item(&connect).build()?;
            let start = MenuItemBuilder::with_id("backend-start", "Start backend").build(app)?;
            let stop = MenuItemBuilder::with_id("backend-stop", "Stop backend").build(app)?;
            let auto = CheckMenuItemBuilder::with_id("backend-autostart", "Start backend automatically")
                .checked(stored_autostart().unwrap_or(true))
                .build(app)?;
            let backend = SubmenuBuilder::new(app, "Backend").item(&start).item(&stop).separator().item(&auto).build()?;
            app.set_menu(MenuBuilder::new(app).item(&view).item(&backend).item(&help).build()?)?;
            app.manage(auto);
            let handle = app.handle().clone();
            tauri::async_runtime::spawn(async move { check_for_update(handle, false).await });
            // Off the main thread: asking `av` for the edition starts a process.
            let choice = app.state::<tauri::menu::CheckMenuItem<tauri::Wry>>().inner().clone();
            std::thread::spawn(move || {
                let enabled = autostart_enabled();
                let _ = choice.set_checked(enabled);
                if enabled {
                    start_backend();
                }
            });
            Ok(())
        })
        .on_menu_event(|app, event| {
            let handle = app.app_handle().clone();
            match event.id().as_ref() {
                page @ ("connection" | "account") => {
                    let route = if page == "connection" { "/connect" } else { "/account" };
                    if let Some(window) = handle.get_webview_window("main") {
                        let _ = window.eval(format!("window.location.assign('{route}')"));
                    }
                }
                "check-update" => {
                    tauri::async_runtime::spawn(async move { check_for_update(handle, true).await });
                }
                "backend-start" => {
                    std::thread::spawn(move || {
                        let ok = start_backend();
                        let text = if ok { "The backend is running." } else { "The backend could not be started. It belongs to AV Main and needs Docker: is AV Main installed and Docker running?" };
                        handle.dialog().message(text).show(|_| {});
                    });
                }
                "backend-stop" => {
                    std::thread::spawn(move || {
                        let text = if stop_backend() { "The backend was stopped." } else { "The backend could not be stopped (is it running?)." };
                        handle.dialog().message(text).show(|_| {});
                    });
                }
                "backend-autostart" => {
                    if let Some(item) = handle.try_state::<tauri::menu::CheckMenuItem<tauri::Wry>>() {
                        set_autostart(item.is_checked().unwrap_or(true));
                    }
                }
                _ => {}
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running Aether-Vault");
}
