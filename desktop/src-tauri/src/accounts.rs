//! The accounts on this computer, in the same files as the CLI (`python/av_engine/accounts_store.py`):
//! `~/.aether-vault/accounts.json`, `device.key`, `accounts.lock` and the short-lived unlock files.
//! A change here needs the same change there; `tests/desktop_vectors.json` keeps the formats together.

use aes_gcm::aead::{Aead, KeyInit, Payload};
use aes_gcm::{Aes256Gcm, Nonce};
use base64::engine::general_purpose::STANDARD as B64;
use base64::Engine;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const UNLOCK_SECONDS: f64 = 900.0;
const FREE_TRIES: u64 = 5;
const LAST_TRY: u64 = 10;

pub type Result<T> = std::result::Result<T, String>;

pub struct Store {
    pub dir: PathBuf,
}

fn now() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

fn random<const N: usize>() -> Result<[u8; N]> {
    let mut out = [0u8; N];
    getrandom::fill(&mut out).map_err(|e| e.to_string())?;
    Ok(out)
}

fn decode(text: &str) -> Result<Vec<u8>> {
    B64.decode(text).map_err(|_| "the stored account data is damaged".to_string())
}

/// 64 bytes is what Python's `hashlib.scrypt` gives by default (the PIN hash); the wrapping key is its first 32.
pub fn scrypt(pin: &str, salt: &[u8]) -> [u8; 64] {
    let params = scrypt::Params::new(14, 8, 1, 32).expect("fixed scrypt parameters");
    let mut out = [0u8; 64];
    scrypt::scrypt(pin.as_bytes(), salt, &params, &mut out).expect("64 bytes is a valid length");
    out
}

pub fn seal(key: &[u8], plain: &[u8], name: &str) -> Result<String> {
    let nonce = random::<12>()?;
    let cipher = Aes256Gcm::new_from_slice(key).map_err(|e| e.to_string())?;
    let sealed = cipher
        .encrypt(Nonce::from_slice(&nonce), Payload { msg: plain, aad: name.as_bytes() })
        .map_err(|e| e.to_string())?;
    Ok(B64.encode([nonce.as_slice(), &sealed].concat()))
}

pub fn open(key: &[u8], sealed: &str, name: &str) -> Result<Vec<u8>> {
    let raw = decode(sealed)?;
    let broken = || format!("the stored sign-in of '{name}' cannot be decrypted; sign in again");
    if raw.len() < 12 {
        return Err(broken());
    }
    let cipher = Aes256Gcm::new_from_slice(key).map_err(|e| e.to_string())?;
    cipher
        .decrypt(Nonce::from_slice(&raw[..12]), Payload { msg: &raw[12..], aad: name.as_bytes() })
        .map_err(|_| broken())
}

fn private(path: &Path) {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = fs::set_permissions(path, fs::Permissions::from_mode(0o600));
    }
    #[cfg(not(unix))]
    let _ = path;
}

fn write_json(path: &Path, value: &Value) -> Result<()> {
    let text = serde_json::to_string_pretty(value).map_err(|e| e.to_string())?;
    let temp = path.with_extension(format!("tmp-{}", std::process::id()));
    fs::write(&temp, text).map_err(|e| e.to_string())?;
    private(&temp);
    fs::rename(&temp, path).map_err(|e| e.to_string())
}

fn valid_name(name: &str) -> bool {
    let mut chars = name.chars();
    name.len() <= 64
        && chars.next().is_some_and(|c| c.is_ascii_alphanumeric())
        && chars.all(|c| c.is_ascii_alphanumeric() || "._@-".contains(c))
}

fn valid_pin(pin: &str) -> bool {
    pin.len() == 4 && pin.bytes().all(|b| b.is_ascii_digit())
}

fn trim_url(url: &str) -> String {
    url.trim().trim_end_matches('/').to_string()
}

impl Store {
    pub fn for_user() -> Result<Store> {
        let home = std::env::var_os("USERPROFILE")
            .or_else(|| std::env::var_os("HOME"))
            .ok_or("no home folder")?;
        Ok(Store { dir: PathBuf::from(home).join(".aether-vault") })
    }

    fn path(&self) -> PathBuf {
        self.dir.join("accounts.json")
    }

    pub fn load(&self) -> Result<Value> {
        match fs::read_to_string(self.path()) {
            Ok(text) => serde_json::from_str::<Value>(&text)
                .ok()
                .filter(|v| v["accounts"].is_object())
                .ok_or_else(|| format!("{} cannot be read; move it aside to start over", self.path().display())),
            Err(err) if err.kind() == std::io::ErrorKind::NotFound => {
                Ok(json!({"version": 1, "active": null, "accounts": {}}))
            }
            Err(err) => Err(err.to_string()),
        }
    }

    fn save(&self, data: &Value) -> Result<()> {
        write_json(&self.path(), data)
    }

    /// Runs `work` while this process is the only writer (the CLI locks the same file).
    fn locked<T>(&self, work: impl FnOnce() -> Result<T>) -> Result<T> {
        fs::create_dir_all(&self.dir).map_err(|e| e.to_string())?;
        let file = fs::OpenOptions::new()
            .read(true)
            .append(true)
            .create(true)
            .open(self.dir.join("accounts.lock"))
            .map_err(|e| e.to_string())?;
        let started = Instant::now();
        while file.try_lock().is_err() {
            if started.elapsed() > Duration::from_secs(30) {
                return Err("another process is holding the account file".into());
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        let result = work();
        let _ = file.unlock();
        result
    }

    fn device_key(&self) -> Result<Vec<u8>> {
        let path = self.dir.join("device.key");
        if !path.exists() {
            fs::create_dir_all(&self.dir).map_err(|e| e.to_string())?;
            if let Ok(mut file) = fs::OpenOptions::new().write(true).create_new(true).open(&path) {
                file.write_all(&random::<32>()?).map_err(|e| e.to_string())?;
                private(&path);
            }
        }
        fs::read(path).map_err(|e| e.to_string())
    }

    pub fn stay_key(&self) -> Result<Vec<u8>> {
        let mut hash = Sha256::new();
        hash.update(b"av-stay-signed-in");
        hash.update(self.device_key()?);
        Ok(hash.finalize().to_vec())
    }

    pub fn pin_key(&self, pin: &str) -> Result<Vec<u8>> {
        Ok(scrypt(pin, &self.device_key()?)[..32].to_vec())
    }

    fn unlock_file(&self, name: &str) -> PathBuf {
        let digest = Sha256::digest(name.as_bytes());
        let hex: String = digest.iter().take(8).map(|b| format!("{b:02x}")).collect();
        self.dir.join(format!("unlock-{hex}.json"))
    }

    fn unlocked_key(&self, name: &str) -> Option<Vec<u8>> {
        let path = self.unlock_file(name);
        let data: Value = serde_json::from_str(&fs::read_to_string(&path).ok()?).ok()?;
        if now() >= data["until"].as_f64().unwrap_or(0.0) {
            let _ = fs::remove_file(path);
            return None;
        }
        decode(data["key"].as_str()?).ok()
    }

    pub fn is_locked(&self, name: &str, entry: &Value) -> bool {
        if entry["locked"].as_bool() == Some(true) {
            return true;
        }
        !entry["pin"].is_null() && entry["stay_signed_in"].as_bool() == Some(false) && self.unlocked_key(name).is_none()
    }

    fn wrap_key(&self, name: &str, entry: &Value) -> Result<Vec<u8>> {
        if entry["stay_signed_in"].as_bool() != Some(false) {
            return open(&self.stay_key()?, entry["wrapped"].as_str().unwrap_or(""), name);
        }
        self.unlocked_key(name).ok_or_else(|| format!("'{name}' is locked"))
    }

    fn set_tokens(&self, name: &str, entry: &mut Value, payload: &Value, wrap: Option<Vec<u8>>) -> Result<()> {
        let wrap = match wrap {
            Some(key) => key,
            None => {
                let key = random::<32>()?.to_vec();
                entry["wrapped"] = json!(seal(&self.stay_key()?, &key, name)?);
                key
            }
        };
        entry["tokens"] = json!(seal(&wrap, payload.to_string().as_bytes(), name)?);
        Ok(())
    }

    fn tokens_of(&self, name: &str, entry: &Value) -> Result<Option<Value>> {
        let Some(sealed) = entry["tokens"].as_str() else { return Ok(None) };
        let plain = open(&self.wrap_key(name, entry)?, sealed, name)?;
        serde_json::from_slice(&plain).map(Some).map_err(|_| "the stored sign-in is damaged".into())
    }

    fn entry_of(data: &Value, name: &str) -> Result<Value> {
        data["accounts"]
            .get(name)
            .cloned()
            .ok_or_else(|| format!("no account named '{name}'"))
    }

    /// What the account switcher shows; never a token.
    pub fn describe(&self) -> Result<Vec<Value>> {
        let data = self.load()?;
        let accounts = data["accounts"].as_object().cloned().unwrap_or_default();
        let mut out: Vec<Value> = accounts
            .iter()
            .map(|(name, e)| {
                json!({"name": name, "kind": e["kind"], "url": e["url"], "login": e["login"],
                       "workspace": e["workspace"], "active": data["active"] == json!(name),
                       "pin": !e["pin"].is_null(), "stay_signed_in": e["stay_signed_in"],
                       "locked": self.is_locked(name, e), "signed_in": e["tokens"].is_string()})
            })
            .collect();
        out.sort_by(|a, b| a["name"].as_str().cmp(&b["name"].as_str()));
        Ok(out)
    }

    /// Adds or signs in again, and makes it the active account. `kind` is `private` or `server`.
    pub fn add(&self, name: &str, kind: &str, url: Option<&str>, login: Option<&str>, tokens: Option<&Value>,
               workspace: Option<&str>) -> Result<()> {
        if !valid_name(name) {
            return Err("an account name has up to 64 letters, digits, dots, dashes, underscores or @".into());
        }
        if kind != "private" && kind != "server" {
            return Err("unknown account kind".into());
        }
        let url = url.map(trim_url).filter(|u| !u.is_empty());
        self.locked(|| {
            let mut data = self.load()?;
            let existing = data["accounts"].get(name).cloned();
            if let Some(e) = &existing {
                if e["kind"] != json!(kind) || e["url"] != json!(url) {
                    return Err(format!("an account named '{name}' already exists"));
                }
            }
            let mut entry = existing.unwrap_or_else(|| {
                json!({"kind": kind, "url": url, "login": null, "workspace": null, "pin": null,
                       "stay_signed_in": true, "locked": false, "fails": 0, "wait_until": 0,
                       "wrapped": null, "tokens": null})
            });
            if let Some(login) = login {
                entry["login"] = json!(login);
            }
            entry["workspace"] = json!(workspace);
            entry["locked"] = json!(false);
            entry["fails"] = json!(0);
            entry["wait_until"] = json!(0);
            if let Some(payload) = tokens {
                if !entry["pin"].is_null() && entry["stay_signed_in"].as_bool() == Some(false) {
                    entry["pin"] = Value::Null; // a fresh sign-in replaces a forgotten PIN
                    entry["stay_signed_in"] = json!(true);
                }
                self.set_tokens(name, &mut entry, payload, None)?;
            }
            data["accounts"][name] = entry;
            data["active"] = json!(name);
            self.save(&data)
        })
    }

    pub fn use_account(&self, name: &str) -> Result<()> {
        self.locked(|| {
            let mut data = self.load()?;
            Self::entry_of(&data, name)?;
            data["active"] = json!(name);
            self.save(&data)
        })
    }

    pub fn remove(&self, name: &str) -> Result<()> {
        self.locked(|| {
            let mut data = self.load()?;
            Self::entry_of(&data, name)?;
            if let Some(accounts) = data["accounts"].as_object_mut() {
                accounts.remove(name);
            }
            let _ = fs::remove_file(self.unlock_file(name));
            if data["active"] == json!(name) {
                let next = data["accounts"].as_object().and_then(|a| a.keys().next().cloned());
                data["active"] = json!(next);
            }
            self.save(&data)
        })
    }

    pub fn sign_out(&self, name: &str) -> Result<()> {
        self.locked(|| {
            let mut data = self.load()?;
            let mut entry = Self::entry_of(&data, name)?;
            entry["tokens"] = Value::Null;
            entry["wrapped"] = Value::Null;
            data["accounts"][name] = entry;
            self.save(&data)
        })
    }

    /// Counts wrong tries: after five each one costs a wait that doubles, the tenth deletes the stored sign-in.
    fn check_pin(&self, data: &mut Value, name: &str, pin: &str) -> Result<()> {
        let mut entry = Self::entry_of(data, name)?;
        if entry["pin"].is_null() {
            return Err(format!("'{name}' has no PIN"));
        }
        let waited = entry["wait_until"].as_f64().unwrap_or(0.0);
        if now() < waited {
            return Err(format!("too many wrong PINs: wait {} seconds", (waited - now()) as u64 + 1));
        }
        let salt = decode(entry["pin"]["salt"].as_str().unwrap_or(""))?;
        let expected = decode(entry["pin"]["hash"].as_str().unwrap_or(""))?;
        let given = if valid_pin(pin) { scrypt(pin, &salt).to_vec() } else { Vec::new() };
        let same = given.len() == expected.len()
            && given.iter().zip(&expected).fold(0u8, |acc, (a, b)| acc | (a ^ b)) == 0;
        if same {
            data["accounts"][name]["fails"] = json!(0);
            data["accounts"][name]["wait_until"] = json!(0);
            return Ok(());
        }
        let fails = entry["fails"].as_u64().unwrap_or(0) + 1;
        entry["fails"] = json!(fails);
        if fails >= LAST_TRY {
            for field in ["wrapped", "tokens", "pin"] {
                entry[field] = Value::Null;
            }
            entry["stay_signed_in"] = json!(true);
            entry["locked"] = json!(false);
            entry["fails"] = json!(0);
            entry["wait_until"] = json!(0);
            data["accounts"][name] = entry;
            self.save(data)?;
            return Err("ten wrong PINs: the stored sign-in was deleted, sign in again".into());
        }
        if fails >= FREE_TRIES {
            entry["wait_until"] = json!(now() + 60.0 * f64::from(1u32 << (fails - FREE_TRIES)));
        }
        data["accounts"][name] = entry;
        self.save(data)?;
        Err("wrong PIN".into())
    }

    /// Sets or changes the PIN; `stay` also chooses "stay signed in" or "always ask".
    pub fn set_pin(&self, name: &str, pin: &str, old: Option<&str>, stay: Option<bool>) -> Result<()> {
        if !valid_pin(pin) {
            return Err("a PIN is exactly four digits".into());
        }
        self.locked(|| {
            let mut data = self.load()?;
            if !Self::entry_of(&data, name)?["pin"].is_null() {
                self.check_pin(&mut data, name, old.unwrap_or(""))?;
            }
            let mut entry = Self::entry_of(&data, name)?;
            let wrap = if entry["tokens"].is_string() {
                let current = if !entry["pin"].is_null() && entry["stay_signed_in"].as_bool() == Some(false) {
                    self.pin_key(old.unwrap_or(""))?
                } else {
                    self.stay_key()?
                };
                Some(open(&current, entry["wrapped"].as_str().unwrap_or(""), name)?)
            } else {
                None
            };
            let salt = random::<16>()?;
            entry["pin"] = json!({"salt": B64.encode(salt), "hash": B64.encode(scrypt(pin, &salt))});
            if let Some(stay) = stay {
                entry["stay_signed_in"] = json!(stay);
            }
            if let Some(wrap) = wrap {
                let key = if entry["stay_signed_in"].as_bool() != Some(false) { self.stay_key()? }
                          else { self.pin_key(pin)? };
                entry["wrapped"] = json!(seal(&key, &wrap, name)?);
            }
            let _ = fs::remove_file(self.unlock_file(name));
            data["accounts"][name] = entry;
            self.save(&data)
        })
    }

    pub fn lock(&self, name: &str) -> Result<()> {
        self.locked(|| {
            let mut data = self.load()?;
            if Self::entry_of(&data, name)?["pin"].is_null() {
                return Err(format!("'{name}' has no PIN: set one before locking it"));
            }
            data["accounts"][name]["locked"] = json!(true);
            let _ = fs::remove_file(self.unlock_file(name));
            self.save(&data)
        })
    }

    pub fn unlock(&self, name: &str, pin: &str) -> Result<()> {
        self.locked(|| {
            let mut data = self.load()?;
            self.check_pin(&mut data, name, pin)?;
            let entry = Self::entry_of(&data, name)?;
            data["accounts"][name]["locked"] = json!(false);
            if entry["stay_signed_in"].as_bool() == Some(false) && entry["wrapped"].is_string() {
                let key = open(&self.pin_key(pin)?, entry["wrapped"].as_str().unwrap_or(""), name)?;
                write_json(&self.unlock_file(name),
                           &json!({"key": B64.encode(key), "until": now() + UNLOCK_SECONDS}))?;
            }
            self.save(&data)
        })
    }

    /// The access token of an account, refreshed when it is about to expire. `refresh` posts the refresh token and
    /// returns the new payload, `None` when the server ended the sign-in, or an error when it cannot be reached.
    pub fn access_token(&self, name: &str,
                        refresh: impl FnOnce(&str, &str) -> Result<Option<Value>>) -> Result<Option<String>> {
        let stale = |p: &Value| p["refresh"].is_string() && now() > p["expires_at"].as_f64().unwrap_or(0.0) - 60.0;
        let data = self.load()?;
        let entry = Self::entry_of(&data, name)?;
        if self.is_locked(name, &entry) {
            return Err(format!("'{name}' is locked"));
        }
        let Some(payload) = self.tokens_of(name, &entry)? else { return Ok(None) };
        if !stale(&payload) {
            return Ok(payload["access"].as_str().map(String::from));
        }
        // Held across the refresh: a refresh token used twice ends the sign-in on the server.
        self.locked(|| {
            let mut data = self.load()?;
            let mut entry = Self::entry_of(&data, name)?;
            let Some(payload) = self.tokens_of(name, &entry)? else { return Ok(None) };
            if !stale(&payload) {
                return Ok(payload["access"].as_str().map(String::from));
            }
            let url = entry["url"].as_str().unwrap_or("").to_string();
            let fresh = match refresh(&url, payload["refresh"].as_str().unwrap_or("")) {
                Ok(fresh) => fresh,
                Err(_) => return Ok(payload["access"].as_str().map(String::from)), // offline: try again later
            };
            match &fresh {
                None => {
                    entry["tokens"] = Value::Null;
                    entry["wrapped"] = Value::Null;
                }
                Some(new) => {
                    let wrap = self.wrap_key(name, &entry)?;
                    self.set_tokens(name, &mut entry, new, Some(wrap))?;
                }
            }
            data["accounts"][name] = entry;
            self.save(&data)?;
            Ok(fresh.and_then(|p| p["access"].as_str().map(String::from)))
        })
    }
}

/// `POST {url}/api/account/refresh`.
pub fn http_refresh(url: &str, token: &str) -> Result<Option<Value>> {
    let agent: ureq::Agent = ureq::Agent::config_builder()
        .timeout_global(Some(Duration::from_secs(10)))
        .http_status_as_error(false)
        .build()
        .into();
    let mut response = agent
        .post(format!("{url}/api/account/refresh"))
        .header("content-type", "application/json")
        .send(json!({"refresh_token": token}).to_string())
        .map_err(|e| e.to_string())?;
    if response.status().as_u16() == 401 {
        return Ok(None);
    }
    if !response.status().is_success() {
        return Err(format!("the server answered {}", response.status()));
    }
    let body: Value = serde_json::from_str(&response.body_mut().read_to_string().map_err(|e| e.to_string())?)
        .map_err(|e| e.to_string())?;
    Ok(Some(json!({"access": body["access_token"], "refresh": body["refresh_token"],
                   "expires_at": now() + body["expires_in"].as_f64().unwrap_or(0.0)})))
}

fn with<T>(work: impl FnOnce(&Store) -> Result<T>) -> Result<T> {
    work(&Store::for_user()?)
}

#[tauri::command]
pub async fn account_list() -> Result<Vec<Value>> {
    with(|s| s.describe())
}

#[tauri::command]
pub async fn account_add(name: String, kind: String, url: Option<String>, login: Option<String>,
                         tokens: Option<Value>, workspace: Option<String>) -> Result<()> {
    with(|s| s.add(&name, &kind, url.as_deref(), login.as_deref(), tokens.as_ref(), workspace.as_deref()))
}

#[tauri::command]
pub async fn account_use(name: String) -> Result<()> {
    with(|s| s.use_account(&name))
}

#[tauri::command]
pub async fn account_remove(name: String) -> Result<()> {
    with(|s| s.remove(&name))
}

#[tauri::command]
pub async fn account_sign_out(name: String) -> Result<()> {
    with(|s| s.sign_out(&name))
}

#[tauri::command]
pub async fn account_lock(name: String) -> Result<()> {
    with(|s| s.lock(&name))
}

#[tauri::command]
pub async fn account_unlock(name: String, pin: String) -> Result<()> {
    with(|s| s.unlock(&name, &pin))
}

#[tauri::command]
pub async fn account_set_pin(name: String, pin: String, old: Option<String>, stay: Option<bool>) -> Result<()> {
    with(|s| s.set_pin(&name, &pin, old.as_deref(), stay))
}

#[tauri::command]
pub async fn account_token(name: String) -> Result<Option<String>> {
    with(|s| s.access_token(&name, http_refresh))
}

#[cfg(test)]
mod tests {
    use super::*;

    const VECTORS: &str = include_str!("../../../tests/desktop_vectors.json");

    fn temp(name: &str) -> Store {
        let dir = std::env::temp_dir().join(format!("av-accounts-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        Store { dir }
    }

    #[test]
    fn agrees_with_the_python_client() {
        let v: Value = serde_json::from_str(VECTORS).unwrap();
        let text = |k: &str| v[k].as_str().unwrap().to_string();
        let store = temp("vectors");
        fs::write(store.dir.join("device.key"), decode(&text("device_key")).unwrap()).unwrap();
        let (name, pin) = (text("name"), text("pin"));
        assert_eq!(store.stay_key().unwrap(), decode(&text("stay_key")).unwrap());
        assert_eq!(store.pin_key(&pin).unwrap(), decode(&text("pin_key")).unwrap());
        assert_eq!(scrypt(&pin, &decode(&text("pin_salt")).unwrap()).to_vec(), decode(&text("pin_hash")).unwrap());
        let wrap = decode(&text("wrap_key")).unwrap();
        assert_eq!(open(&store.stay_key().unwrap(), &text("wrapped_stay"), &name).unwrap(), wrap);
        assert_eq!(open(&store.pin_key(&pin).unwrap(), &text("wrapped_pin"), &name).unwrap(), wrap);
        let payload: Value = serde_json::from_slice(&open(&wrap, &text("tokens"), &name).unwrap()).unwrap();
        assert_eq!(payload, v["payload"]);
        assert!(open(&wrap, &text("tokens"), "bob").is_err());
        assert_eq!(open(&wrap, &seal(&wrap, b"again", &name).unwrap(), &name).unwrap(), b"again");
    }

    #[test]
    fn accounts_pins_locks_and_refreshes() {
        let store = temp("flow");
        let tokens = json!({"access": "a1", "refresh": "r1", "expires_at": now() + 3600.0});
        assert!(store.describe().unwrap().is_empty());
        assert!(store.add("-bad", "server", None, None, None, None).is_err());
        assert!(store.add("ann", "cloud", None, None, None, None).is_err());
        store.add("ann", "server", Some("http://x/"), Some("ann@x"), Some(&tokens), None).unwrap();
        store.add("home", "private", None, None, None, None).unwrap();
        assert!(store.add("ann", "server", Some("http://y"), None, None, None).is_err());
        let seen = store.describe().unwrap();
        assert_eq!(seen[0]["url"], "http://x");
        assert_eq!(seen[1]["active"], true);
        assert!(!seen.iter().any(|a| a.to_string().contains("a1")));
        store.use_account("ann").unwrap();
        assert!(store.use_account("nobody").is_err());
        let never = |_: &str, _: &str| -> Result<Option<Value>> { panic!("no refresh needed") };
        assert_eq!(store.access_token("ann", never).unwrap().as_deref(), Some("a1"));
        assert!(store.lock("ann").is_err());
        assert!(store.set_pin("ann", "12", None, None).is_err());
        store.set_pin("ann", "1234", None, Some(false)).unwrap();
        assert!(store.access_token("ann", never).unwrap_err().contains("locked"));
        assert_eq!(store.unlock("ann", "0000").unwrap_err(), "wrong PIN");
        store.unlock("ann", "1234").unwrap();
        assert_eq!(store.access_token("ann", never).unwrap().as_deref(), Some("a1"));
        store.lock("ann").unwrap();
        store.unlock("ann", "1234").unwrap();
        assert!(store.set_pin("ann", "5678", Some("0000"), Some(true)).is_err());
        store.set_pin("ann", "5678", Some("1234"), Some(true)).unwrap();
        assert_eq!(store.access_token("ann", never).unwrap().as_deref(), Some("a1"));

        let old = json!({"access": "a1", "refresh": "r1", "expires_at": 0});
        store.add("ann", "server", Some("http://x"), None, Some(&old), None).unwrap();
        let offline = |_: &str, _: &str| -> Result<Option<Value>> { Err("offline".into()) };
        assert_eq!(store.access_token("ann", offline).unwrap().as_deref(), Some("a1"));
        let fresh = |url: &str, token: &str| -> Result<Option<Value>> {
            assert_eq!((url, token), ("http://x", "r1"));
            Ok(Some(json!({"access": "a2", "refresh": "r2", "expires_at": 0})))
        };
        assert_eq!(store.access_token("ann", fresh).unwrap().as_deref(), Some("a2"));
        assert_eq!(store.access_token("ann", |_, _| Ok(None)).unwrap(), None);
        assert_eq!(store.access_token("ann", never).unwrap(), None);

        for _ in 0..4 {
            assert_eq!(store.unlock("ann", "0000").unwrap_err(), "wrong PIN");
        }
        assert_eq!(store.unlock("ann", "0000").unwrap_err(), "wrong PIN");
        assert!(store.unlock("ann", "5678").unwrap_err().contains("wait"));
        for _ in 0..5 {
            let mut data = store.load().unwrap();
            data["accounts"]["ann"]["wait_until"] = json!(0);
            store.save(&data).unwrap();
            let _ = store.unlock("ann", "0000");
        }
        assert_eq!(store.describe().unwrap()[0]["pin"], false);
        store.sign_out("ann").unwrap();
        store.remove("ann").unwrap();
        assert!(store.remove("ann").is_err());
        assert_eq!(store.describe().unwrap()[0]["active"], true);
        fs::write(store.path(), "nonsense").unwrap();
        assert!(store.load().is_err());
    }

    #[test]
    fn refresh_speaks_the_servers_protocol() {
        use std::io::Read;
        for (status, expected) in [("200 OK", Some("new")), ("401 Unauthorized", None), ("500 Oops", Some(""))] {
            let server = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
            let url = format!("http://{}", server.local_addr().unwrap());
            let handle = std::thread::spawn(move || {
                let (mut socket, _) = server.accept().unwrap();
                let mut seen = Vec::new();
                let mut buffer = [0u8; 4096];
                while !String::from_utf8_lossy(&seen).contains("refresh_token") {
                    let read = socket.read(&mut buffer).unwrap();
                    seen.extend_from_slice(&buffer[..read]);
                }
                let body = r#"{"access_token":"new","refresh_token":"r","expires_in":900}"#;
                let _ = write!(socket, "HTTP/1.1 {status}\r\ncontent-length: {}\r\nconnection: close\r\n\r\n{body}",
                               body.len());
            });
            let answer = http_refresh(&url, "old");
            handle.join().unwrap();
            match expected {
                Some("") => assert!(answer.is_err()),
                Some(token) => assert_eq!(answer.unwrap().unwrap()["access"], token),
                None => assert!(answer.unwrap().is_none()),
            }
        }
    }
}
