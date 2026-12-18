//! Runs `av` for the app: an argument list (never a shell), only commands in the generated manifest, destructive
//! ones only after a native confirmation, secrets through environment variables.

use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::process::{Command, Stdio};
use tauri::AppHandle;
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons};

const MANIFEST: &str = include_str!("../../../webui/src/lib/cliManifest.json");
const ALLOWED_ENV: [&str; 7] = ["AV_ACCESS_TOKEN", "AV_ACCESS_TOKEN_URL", "AV_ALERT_URL", "AV_STORAGE_ACCESS_KEY_ID",
                                "AV_STORAGE_SECRET_ACCESS_KEY", "AV_STORAGE_CONNECTION_STRING", "ANTHROPIC_API_KEY"];

pub struct Allowed {
    pub name: String,
    pub destructive: bool,
    pub takes_yes: bool,
}

/// The manifest command `argv` starts with (the longest match), if the bridge may run it.
pub fn allowed(argv: &[String]) -> Result<Allowed, String> {
    let manifest: Value = serde_json::from_str(MANIFEST).map_err(|e| e.to_string())?;
    let refuse = || format!("not a command the app runs: {}", argv.join(" "));
    let found = manifest["commands"]
        .as_array()
        .ok_or_else(refuse)?
        .iter()
        .filter_map(|c| {
            let path: Vec<&str> = c["path"].as_array()?.iter().filter_map(|p| p.as_str()).collect();
            (argv.len() >= path.len() && argv.iter().zip(&path).all(|(a, p)| a == p)).then_some((path.len(), c))
        })
        .max_by_key(|(length, _)| *length)
        .map(|(_, c)| c)
        .ok_or_else(refuse)?;
    if found["bridge"] != json!(true) {
        return Err(refuse());
    }
    let takes_yes = found["params"].as_array().is_some_and(|p| p.iter().any(|x| x["flag"] == json!("--yes")));
    let name = found["path"].as_array().map(|p| p.iter().filter_map(|x| x.as_str()).collect::<Vec<_>>().join(" "));
    Ok(Allowed { name: name.unwrap_or_default(), destructive: found["destructive"] == json!(true), takes_yes })
}

pub fn environment(env: &BTreeMap<String, String>) -> Result<(), String> {
    match env.keys().find(|k| !ALLOWED_ENV.contains(&k.as_str())) {
        Some(name) => Err(format!("the app does not pass {name} on")),
        None => Ok(()),
    }
}

pub fn run(program: &str, argv: &[String], cwd: Option<&str>, env: &BTreeMap<String, String>) -> Value {
    let mut command = Command::new(program);
    command.args(["--output", "json"]).args(argv).envs(env).stdin(Stdio::null());
    if let Some(dir) = cwd.filter(|d| !d.is_empty()) {
        command.current_dir(dir);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000);
    }
    match command.output() {
        Ok(out) => json!({"code": out.status.code(), "stdout": String::from_utf8_lossy(&out.stdout),
                          "stderr": String::from_utf8_lossy(&out.stderr)}),
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => json!({"error": "av_not_found"}),
        Err(err) => json!({"error": err.to_string()}),
    }
}

#[tauri::command]
pub async fn av_run(app: AppHandle, argv: Vec<String>, cwd: Option<String>,
                    env: Option<BTreeMap<String, String>>) -> Result<Value, String> {
    let command = allowed(&argv)?;
    let env = env.unwrap_or_default();
    environment(&env)?;
    let mut argv = argv;
    if command.destructive {
        let folder = cwd.clone().unwrap_or_else(|| "the current folder".into());
        let agreed = app
            .dialog()
            .message(format!("Run `av {}` in {folder}?\n\nThis can change or remove data.", argv.join(" ")))
            .title("Please confirm")
            .buttons(MessageDialogButtons::OkCancelCustom(format!("Run {}", command.name), "Cancel".into()))
            .blocking_show();
        if !agreed {
            return Ok(json!({"cancelled": true}));
        }
        if command.takes_yes && !argv.iter().any(|a| a == "--yes") {
            argv.push("--yes".into());
        }
    }
    Ok(run("av", &argv, cwd.as_deref(), &env))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn args(text: &str) -> Vec<String> {
        text.split(' ').map(String::from).collect()
    }

    #[test]
    fn only_manifest_commands_run_and_never_the_owner_keys() {
        assert_eq!(allowed(&args("commit -m hello")).unwrap().name, "commit");
        assert!(!allowed(&args("status")).unwrap().destructive);
        let trash = allowed(&args("trash empty")).unwrap();
        assert!(trash.destructive && trash.takes_yes);
        for refused in ["owner init", "owner login", "watch .", "--output text status", "rm-rf /", "account pin ann", ""] {
            assert!(allowed(&args(refused)).is_err(), "{refused}");
        }
    }

    #[test]
    fn only_listed_variables_are_passed_on_and_a_missing_cli_is_said_so() {
        let mut env = BTreeMap::new();
        env.insert("AV_ACCESS_TOKEN".to_string(), "t".to_string());
        assert!(environment(&env).is_ok());
        env.insert("PATH".to_string(), "/tmp".to_string());
        assert!(environment(&env).unwrap_err().contains("PATH"));
        env.clear();
        assert_eq!(run("definitely-not-a-program", &args("status"), None, &env)["error"], "av_not_found");
        let echoed = run(if cfg!(windows) { "where" } else { "echo" }, &args("status"), Some(""), &env);
        assert!(echoed["stdout"].is_string());
    }
}
