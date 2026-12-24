//! The registry engine is the largest user of memory. The app can stop it when it closes or after a long quiet time,
//! only when nothing else has used it for a while; a stopped registry stays stopped.

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::time::Duration;

/// Seconds without a request from anything but this app before stopping is allowed: at close, and while running.
pub const QUIET_AT_CLOSE: u64 = 120;
pub const QUIET_WHILE_OPEN: u64 = 30 * 60;

/// `others_idle_seconds` of a health answer; None for a registry too old to say.
pub fn others_idle(answer: &str) -> Option<u64> {
    let body = &answer[answer.find('{')?..];
    serde_json::from_str::<serde_json::Value>(body).ok()?.get("others_idle_seconds")?.as_u64()
}

/// Never stop a registry that cannot say whether others use it.
pub fn may_stop(idle: Option<u64>, needed: u64) -> bool {
    idle.is_some_and(|seconds| seconds >= needed)
}

pub fn health() -> Option<String> {
    let addr: SocketAddr = ([127, 0, 0, 1], 8000).into();
    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_secs(2)).ok()?;
    stream.set_read_timeout(Some(Duration::from_secs(3))).ok()?;
    stream.write_all(b"GET /api/health HTTP/1.0\r\nHost: localhost\r\n\r\n").ok()?;
    let mut answer = String::new();
    stream.take(4096).read_to_string(&mut answer).ok()?;
    answer.starts_with("HTTP/1.").then_some(answer)
}

/// Memory per container as Docker prints it, e.g. `aether-vault-engine` -> `210MiB / 31GiB`.
pub fn parse_memory(text: &str) -> std::collections::BTreeMap<String, String> {
    text.lines()
        .filter_map(|line| line.split_once('\t'))
        .filter(|(name, _)| name.starts_with("aether-vault-"))
        .map(|(name, use_)| (name.to_string(), use_.split('/').next().unwrap_or("").trim().to_string()))
        .collect()
}

#[tauri::command]
pub async fn service_memory() -> std::collections::BTreeMap<String, String> {
    crate::output_of("docker", &["stats", "--no-stream", "--format", "{{.Name}}\t{{.MemUsage}}"])
        .map(|text| parse_memory(&text))
        .unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stops_only_when_the_registry_says_others_are_quiet() {
        let answer = "HTTP/1.1 200 OK\r\n\r\n{\"status\":\"ok\",\"others_idle_seconds\":600}";
        assert_eq!(others_idle(answer), Some(600));
        assert_eq!(others_idle("HTTP/1.1 200 OK\r\n\r\n{\"status\":\"ok\"}"), None);
        assert_eq!(others_idle("nothing"), None);
        assert!(may_stop(Some(600), QUIET_AT_CLOSE));
        assert!(!may_stop(Some(600), QUIET_WHILE_OPEN));
        assert!(!may_stop(None, QUIET_AT_CLOSE));
    }

    #[test]
    fn memory_lists_only_our_containers() {
        let parsed = parse_memory("aether-vault-engine\t210MiB / 31GiB\nother\t1GiB / 31GiB\n");
        assert_eq!(parsed.len(), 1);
        assert_eq!(parsed["aether-vault-engine"], "210MiB");
    }
}
