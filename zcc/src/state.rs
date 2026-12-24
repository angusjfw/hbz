//! Where things are kept: `$XDG_STATE_HOME/zcc`, readable only by the user.

use std::{
    fs::{self, File, OpenOptions},
    io::{self, Write},
    os::unix::fs::{DirBuilderExt, OpenOptionsExt},
    path::{Path, PathBuf},
};

pub const NAME: &str = env!("CARGO_PKG_NAME");

pub fn home() -> PathBuf {
    std::env::var_os("HOME").map(PathBuf::from).unwrap_or_else(|| "/".into())
}

pub fn xdg(var: &str, fallback: &str) -> PathBuf {
    std::env::var_os(var)
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
        .unwrap_or_else(|| home().join(fallback))
        .join(NAME)
}

pub fn dir() -> PathBuf {
    xdg("XDG_STATE_HOME", ".local/state")
}

pub fn lines_dir() -> PathBuf {
    dir().join("lines")
}

pub fn make_private_dir(path: &Path) -> io::Result<()> {
    fs::DirBuilder::new().recursive(true).mode(0o700).create(path)
}

/// Held while a state file is read and replaced, so shells don't overwrite each
/// other's changes. Released when dropped.
pub struct Lock(#[allow(dead_code)] File);

pub fn lock() -> io::Result<Lock> {
    make_private_dir(&dir())?;
    let file =
        OpenOptions::new().create(true).append(true).mode(0o600).open(dir().join("lock"))?;
    file.lock()?;
    Ok(Lock(file))
}

/// Replaces a file in one step, so a reader sees the old or the new version.
pub fn write(path: &Path, bytes: &[u8]) -> io::Result<()> {
    let tmp = path.with_extension(format!("tmp{}", std::process::id()));
    let mut file =
        OpenOptions::new().create(true).write(true).truncate(true).mode(0o600).open(&tmp)?;
    file.write_all(bytes)?;
    fs::rename(&tmp, path)
}

pub fn append(path: &Path, bytes: &[u8]) -> io::Result<()> {
    OpenOptions::new().create(true).append(true).mode(0o600).open(path)?.write_all(bytes)
}

/// A missing or damaged file reads as empty.
pub fn read_json<T: serde::de::DeserializeOwned + Default>(path: &Path) -> T {
    fs::read(path).ok().and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or_default()
}

pub fn write_json<T: serde::Serialize>(path: &Path, value: &T) -> io::Result<()> {
    write(path, &serde_json::to_vec_pretty(value).expect("state serialises"))
}

pub fn now() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}
