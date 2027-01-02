//! This computer's identity as two keyed hashes, as in `python/av_engine/device.py`.
//! The raw machine id and MAC address never leave the computer.

use hmac::{Hmac, Mac};
use serde_json::{json, Value};
use sha2::Sha256;

const KEY: &[u8] = b"aether-vault/device/v1";

pub fn hashed(value: &str) -> Option<String> {
    let value = value.trim().to_lowercase();
    if value.is_empty() {
        return None;
    }
    let mut mac = <Hmac<Sha256> as Mac>::new_from_slice(KEY).expect("HMAC takes any key length");
    mac.update(value.as_bytes());
    Some(mac.finalize().into_bytes().iter().map(|b| format!("{b:02x}")).collect())
}

#[cfg(windows)]
fn machine_id() -> Option<String> {
    let text = crate::output_of("reg", &["query", r"HKLM\SOFTWARE\Microsoft\Cryptography", "/v", "MachineGuid",
                                        "/reg:64"])?;
    parse_reg(&text)
}

#[cfg(target_os = "macos")]
fn machine_id() -> Option<String> {
    let text = crate::output_of("ioreg", &["-rd1", "-c", "IOPlatformExpertDevice"])?;
    parse_ioreg(&text)
}

#[cfg(all(unix, not(target_os = "macos")))]
fn machine_id() -> Option<String> {
    ["/etc/machine-id", "/var/lib/dbus/machine-id"]
        .iter()
        .filter_map(|p| std::fs::read_to_string(p).ok())
        .map(|s| s.trim().to_string())
        .find(|s| !s.is_empty())
}

#[allow(dead_code)]
fn parse_reg(text: &str) -> Option<String> {
    let line = text.lines().find(|l| l.contains("MachineGuid"))?;
    line.split_whitespace().last().map(String::from)
}

#[allow(dead_code)]
fn parse_ioreg(text: &str) -> Option<String> {
    let line = text.lines().find(|l| l.contains("IOPlatformUUID"))?;
    line.split('"').nth_back(1).map(String::from)
}

fn mac() -> Option<String> {
    let address = mac_address::get_mac_address().ok()??;
    Some(address.bytes().iter().map(|b| format!("{b:02x}")).collect())
}

#[tauri::command]
pub async fn device_hashes() -> Value {
    json!({"machine_hash": machine_id().and_then(|v| hashed(&v)), "mac_hash": mac().and_then(|v| hashed(&v))})
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hashes_like_the_python_client() {
        let v: Value = serde_json::from_str(include_str!("../../../tests/desktop_vectors.json")).unwrap();
        assert_eq!(hashed(v["device_input"].as_str().unwrap()).as_deref(), v["device_hash"].as_str());
        assert_eq!(hashed("   "), None);
    }

    #[test]
    fn reads_the_system_tools_answers() {
        assert_eq!(parse_reg("\n    MachineGuid    REG_SZ    ab-12\n").as_deref(), Some("ab-12"));
        assert_eq!(parse_ioreg("  \"IOPlatformUUID\" = \"AA-BB\"\n").as_deref(), Some("AA-BB"));
        assert_eq!(parse_reg("nothing"), None);
        let both = tauri::async_runtime::block_on(device_hashes());
        assert!(both["machine_hash"].as_str().is_none_or(|h| h.len() == 64));
    }
}
