//! Switches for the three backend services, for the desktop app's Backend screen.
//! Containers are started and stopped by name and never removed.

use crate::run_hidden;

/// (service, container), in start order.
pub const SERVICES: [(&str, &str); 3] =
    [("postgres", "aether-vault-db"), ("redis", "aether-vault-redis"), ("engine", "aether-vault-engine")];

/// The containers an action covers; starting the engine also starts what it needs.
pub fn containers(service: &str, start: bool) -> Vec<&'static str> {
    if service == "all" || (service == "engine" && start) {
        return SERVICES.iter().map(|(_, container)| *container).collect();
    }
    SERVICES.iter().filter(|(name, _)| *name == service).map(|(_, container)| *container).collect()
}

fn switch(service: &str, on: bool) -> bool {
    let targets = containers(service, on);
    if targets.is_empty() {
        return false;
    }
    let mut args = vec![if on { "start" } else { "stop" }];
    args.extend(targets);
    run_hidden("docker", &args)
}

fn running(container: &str) -> bool {
    let filter = format!("name=^{container}$");
    let mut command = std::process::Command::new("docker");
    command.args(["ps", "--quiet", "--filter", &filter]);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000);
    }
    command.output().map(|out| out.status.success() && !out.stdout.is_empty()).unwrap_or(false)
}

#[tauri::command]
pub async fn service_status() -> std::collections::BTreeMap<&'static str, bool> {
    SERVICES.iter().map(|(name, container)| (*name, running(container))).collect()
}

#[tauri::command]
pub async fn service_set(service: String, on: bool) -> bool {
    switch(&service, on)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn starting_the_engine_starts_what_it_needs() {
        assert_eq!(containers("engine", true), ["aether-vault-db", "aether-vault-redis", "aether-vault-engine"]);
        assert_eq!(containers("engine", false), ["aether-vault-engine"]);
        assert_eq!(containers("redis", true), ["aether-vault-redis"]);
        assert_eq!(containers("all", false).len(), 3);
        assert!(containers("vault_data; rm", true).is_empty());
        assert!(!switch("unknown", true));
    }
}
