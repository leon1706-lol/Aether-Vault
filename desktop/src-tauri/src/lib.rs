mod accounts;
mod bridge;
mod device;
mod registry;
mod services;

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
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
            // With auto-update on, the start-up check installs without asking.
            if !interactive && auto_update_on() {
                if update.download_and_install(|_, _| {}, || {}).await.is_ok() {
                    app.restart();
                }
                return;
            }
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

struct QuietItem(tauri::menu::CheckMenuItem<tauri::Wry>);

struct StopItems(tauri::menu::CheckMenuItem<tauri::Wry>, tauri::menu::CheckMenuItem<tauri::Wry>);

fn desktop_flag(key: &str) -> bool {
    user_file("desktop.json").and_then(|path| read_flag(&path, key)).unwrap_or(false)
}

/// Asked once, after the app first started the registry.
fn ask_about_stopping(app: &tauri::AppHandle) {
    use tauri_plugin_dialog::{DialogExt, MessageDialogButtons};
    let Some(path) = user_file("desktop.json") else { return };
    if read_flag(&path, "asked_stop_registry").is_some() {
        return;
    }
    let stop = app
        .dialog()
        .message("The registry keeps using memory while it runs. Should it stop when you close this app? \
                  It is left running while other devices or jobs use it. You can change this in the Backend menu.")
        .buttons(MessageDialogButtons::OkCancelCustom("Stop it when I close".into(), "Keep it running".into()))
        .blocking_show();
    write_flag(&path, "stop_registry_on_close", stop);
    write_flag(&path, "asked_stop_registry", true);
    if let Some(items) = app.try_state::<StopItems>() {
        let _ = items.0.set_checked(stop);
    }
}

/// While the app is open and unused: looks once a minute, stops after 30 quiet minutes. Ends with the app.
fn stop_when_idle(app: tauri::AppHandle) {
    std::thread::spawn(move || {
        let mut unused: u64 = 0;
        loop {
            std::thread::sleep(Duration::from_secs(60));
            let focused = app.get_webview_window("main").and_then(|w| w.is_focused().ok()).unwrap_or(false);
            unused = if focused { 0 } else { unused + 60 };
            if unused >= registry::QUIET_WHILE_OPEN
                && desktop_flag("stop_registry_idle")
                && registry::may_stop(registry::health().as_deref().and_then(registry::others_idle), registry::QUIET_WHILE_OPEN)
            {
                stop_backend();
                unused = 0;
            }
        }
    });
}

fn stop_on_close() {
    if desktop_flag("stop_registry_on_close")
        && registry::may_stop(registry::health().as_deref().and_then(registry::others_idle), registry::QUIET_AT_CLOSE)
    {
        stop_backend();
    }
}

struct AutoUpdateItem(tauri::menu::CheckMenuItem<tauri::Wry>);

const CONTAINERS: [&str; 3] = ["aether-vault-db", "aether-vault-redis", "aether-vault-engine"];

/// A file in `~/.aether-vault`, which the app shares with `av` so menu and CLI agree.
fn user_file(name: &str) -> Option<PathBuf> {
    let home = std::env::var_os("USERPROFILE").or_else(|| std::env::var_os("HOME"))?;
    Some(PathBuf::from(home).join(".aether-vault").join(name))
}

fn read_flag(path: &Path, key: &str) -> Option<bool> {
    let text = std::fs::read_to_string(path).ok()?;
    serde_json::from_str::<serde_json::Value>(&text).ok()?.get(key)?.as_bool()
}

/// Changes one switch and keeps everything else in the file.
fn write_flag(path: &Path, key: &str, enabled: bool) {
    let mut value = std::fs::read_to_string(path)
        .ok()
        .and_then(|text| serde_json::from_str::<serde_json::Value>(&text).ok())
        .filter(|value| value.is_object())
        .unwrap_or_else(|| serde_json::json!({}));
    value[key] = serde_json::Value::Bool(enabled);
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    // Written beside and renamed over, so `av` reading at the same moment never sees half a file.
    let temp = path.with_extension("tmp");
    if std::fs::write(&temp, serde_json::to_string_pretty(&value).unwrap_or_default()).is_ok() {
        if std::fs::rename(&temp, path).is_err() {
            let _ = std::fs::remove_file(&temp);
        }
    }
}

fn stored_autostart() -> Option<bool> {
    read_flag(&user_file("desktop.json")?, "autostart_backend")
}

/// The switch of `av update --enable-auto-update`.
fn auto_update_on() -> bool {
    user_file("config.json").and_then(|path| read_flag(&path, "auto_update")).unwrap_or(false)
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
    if let Some(path) = user_file("desktop.json") {
        write_flag(&path, "autostart_backend", enabled);
    }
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
/// The Driver's state and the quiet setting as the files say them: reading starts no `av` process.
fn state_files(driver_home: Option<PathBuf>, quiet: Option<PathBuf>) -> String {
    let read = |path: Option<PathBuf>| path.and_then(|p| std::fs::read_to_string(p).ok()).unwrap_or_default();
    format!("{}\n{}", read(driver_home.map(|home| home.join("state.json"))), read(quiet))
}

#[tauri::command]
fn driver_state() -> String {
    let home = std::env::var_os("AV_DRIVER_HOME").map(PathBuf::from).or_else(|| user_file("driver"));
    state_files(home, user_file("quiet.json"))
}

/// Whether the quiet setting is "on"; "auto" shows as unticked.
fn quiet_on(path: Option<PathBuf>) -> bool {
    path.and_then(|p| std::fs::read_to_string(p).ok())
        .and_then(|text| serde_json::from_str::<serde_json::Value>(&text).ok())
        .map(|value| value["mode"] == "on")
        .unwrap_or(false)
}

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
mod driver_state_tests {
    use super::{quiet_on, state_files};

    #[test]
    fn missing_files_read_as_empty_and_only_on_counts() {
        let dir = std::env::temp_dir().join(format!("av-driver-state-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let quiet = dir.join("quiet.json");
        assert_eq!(state_files(Some(dir.clone()), Some(quiet.clone())), "\n");
        assert!(!quiet_on(Some(quiet.clone())) && !quiet_on(None));
        std::fs::write(dir.join("state.json"), "{}").unwrap();
        std::fs::write(&quiet, r#"{"mode": "on"}"#).unwrap();
        assert_eq!(state_files(Some(dir.clone()), Some(quiet.clone())), "{}\n{\"mode\": \"on\"}");
        assert!(quiet_on(Some(quiet)));
        std::fs::remove_dir_all(dir).unwrap();
    }
}

#[cfg(test)]
mod settings_tests {
    use super::{read_flag, write_flag};

    #[test]
    fn a_switch_changes_without_losing_the_other_settings() {
        let path = std::env::temp_dir().join(format!("av-flags-{}", std::process::id())).join("config.json");
        assert_eq!(read_flag(&path, "auto_update"), None);
        write_flag(&path, "auto_update", true);
        std::fs::write(&path, r#"{"profile": "laptop", "auto_update": true}"#).unwrap();
        write_flag(&path, "auto_update", false);
        assert_eq!(read_flag(&path, "auto_update"), Some(false));
        assert!(std::fs::read_to_string(&path).unwrap().contains("laptop"));
        assert!(!path.with_extension("tmp").exists());
        std::fs::remove_dir_all(path.parent().unwrap()).unwrap();
    }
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
            accounts::account_set_pin, accounts::account_token, open_external, driver_state, registry::service_memory
        ])
        .setup(|app| {
            let check = MenuItemBuilder::with_id("check-update", "Check for updates").build(app)?;
            let automatic = CheckMenuItemBuilder::with_id("auto-update", "Update automatically")
                .checked(auto_update_on())
                .build(app)?;
            let help = SubmenuBuilder::new(app, "Help").item(&check).item(&automatic).build()?;
            let connect = MenuItemBuilder::with_id("connection", "Connection…").build(app)?;
            let accounts = MenuItemBuilder::with_id("account", "Accounts…").build(app)?;
            let view = SubmenuBuilder::new(app, "Account").item(&accounts).item(&connect).build()?;
            let start = MenuItemBuilder::with_id("backend-start", "Start backend").build(app)?;
            let stop = MenuItemBuilder::with_id("backend-stop", "Stop backend").build(app)?;
            let auto = CheckMenuItemBuilder::with_id("backend-autostart", "Start backend automatically")
                .checked(stored_autostart().unwrap_or(true))
                .build(app)?;
            let on_close = CheckMenuItemBuilder::with_id("stop-on-close", "Stop the registry when I close the app")
                .checked(desktop_flag("stop_registry_on_close"))
                .build(app)?;
            let when_idle = CheckMenuItemBuilder::with_id("stop-idle", "Stop the registry after 30 minutes without use")
                .checked(desktop_flag("stop_registry_idle"))
                .build(app)?;
            let backend = SubmenuBuilder::new(app, "Backend").item(&start).item(&stop).separator().item(&auto)
                .item(&on_close).item(&when_idle).build()?;
            app.manage(StopItems(on_close, when_idle));
            stop_when_idle(app.handle().clone());
            let quiet = CheckMenuItemBuilder::with_id("quiet", "Quiet mode").checked(quiet_on(user_file("quiet.json"))).build(app)?;
            let driver = SubmenuBuilder::new(app, "Driver").item(&quiet).build()?;
            app.set_menu(MenuBuilder::new(app).item(&view).item(&backend).item(&driver).item(&help).build()?)?;
            app.manage(QuietItem(quiet));
            #[cfg(any(windows, target_os = "macos"))]
            {
                let choice = CheckMenuItemBuilder::with_id("quiet", "Quiet mode").checked(quiet_on(user_file("quiet.json"))).build(app)?;
                let tray = tauri::menu::MenuBuilder::new(app).item(&choice).build()?;
                let mut icon = tauri::tray::TrayIconBuilder::new().menu(&tray).tooltip("Aether-Vault");
                if let Some(image) = app.default_window_icon() {
                    icon = icon.icon(image.clone());
                }
                icon.build(app)?;
            }
            app.manage(auto);
            app.manage(AutoUpdateItem(automatic));
            let handle = app.handle().clone();
            tauri::async_runtime::spawn(async move { check_for_update(handle, false).await });
            // Off the main thread: asking `av` for the edition starts a process.
            let choice = app.state::<tauri::menu::CheckMenuItem<tauri::Wry>>().inner().clone();
            let handle_for_question = app.handle().clone();
            std::thread::spawn(move || {
                let enabled = autostart_enabled();
                let _ = choice.set_checked(enabled);
                if enabled && start_backend() {
                    ask_about_stopping(&handle_for_question);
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
                "auto-update" => {
                    if let (Some(item), Some(path)) = (handle.try_state::<AutoUpdateItem>(), user_file("config.json")) {
                        write_flag(&path, "auto_update", item.0.is_checked().unwrap_or(false));
                    }
                }
                "quiet" => {
                    // Two items share the id (menu and tray): the file says what it was, so a click turns it over.
                    let on = !quiet_on(user_file("quiet.json"));
                    if let Some(item) = handle.try_state::<QuietItem>() {
                        let _ = item.0.set_checked(on);
                    }
                    std::thread::spawn(move || {
                        let argv = ["quiet".to_string(), if on { "on" } else { "auto" }.to_string()];
                        bridge::run("av", &argv, None, &std::collections::BTreeMap::new());
                    });
                }
                "stop-on-close" | "stop-idle" => {
                    if let (Some(items), Some(path)) = (handle.try_state::<StopItems>(), user_file("desktop.json")) {
                        write_flag(&path, "stop_registry_on_close", items.0.is_checked().unwrap_or(false));
                        write_flag(&path, "stop_registry_idle", items.1.is_checked().unwrap_or(false));
                        write_flag(&path, "asked_stop_registry", true);
                    }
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
        .build(tauri::generate_context!())
        .expect("error while running Aether-Vault")
        .run(|_app, event| {
            if let tauri::RunEvent::Exit = event {
                stop_on_close();
            }
        });
}
