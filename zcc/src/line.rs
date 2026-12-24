//! What the assistant remembers about the line being edited.
//!
//! One file for each line, made when the assistant is turned on and deleted when
//! the line is run, abandoned or the assistant is turned off. Only [`Line::begin`]
//! creates it: everything else opens a file that exists and writes in place, so a
//! request still running when the shell deletes it can't bring it back.

use crate::{clean::Clean, lookup::Need, state};
use serde::{Deserialize, Serialize};
use std::{
    fs::{self, File, OpenOptions},
    io::{self, Read, Seek, Write},
    os::unix::fs::OpenOptionsExt,
    path::PathBuf,
    time::{Duration, SystemTime},
};

#[derive(Serialize, Deserialize, Default, Debug)]
#[serde(default)]
pub struct Line {
    #[serde(skip)]
    file: Option<File>,
    /// Permissions given for this line only.
    pub once: Vec<String>,
    /// Context gathered at the first request. It is sent unchanged with each one
    /// after, so the start of the prompt stays the same and can be cached.
    pub context: Option<Clean>,
    pub turns: Vec<Turn>,
    /// Lookups waiting for permission, and the text they were for.
    pub pending: Option<(Clean, Vec<Need>)>,
    pub calls: Vec<Call>,
    pub errors: Vec<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone)]
#[serde(rename_all = "lowercase")]
pub enum Turn {
    Asked { typed: Clean, suggested: Vec<Clean>, said: Option<Clean> },
    Took(Clean),
    Looked { what: Clean, found: Clean },
}

/// One reply from a model, for the log and the evals.
#[derive(Serialize, Deserialize, Debug, Clone)]
pub struct Call {
    /// As the config names it.
    pub model: String,
    /// As the provider names the one that replied, if it says.
    #[serde(default)]
    pub replied: String,
    pub ms: u64,
    pub input: u64,
    pub cached: u64,
    pub output: u64,
}

const STALE: Duration = Duration::from_secs(24 * 60 * 60);

/// The shell's IDs are digits and dashes, so they can't name any other file.
fn path(id: &str) -> io::Result<PathBuf> {
    if id.is_empty() || !id.bytes().all(|b| b.is_ascii_digit() || b == b'-') {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "not a line ID"));
    }
    Ok(state::lines_dir().join(id))
}

impl Line {
    pub fn begin(id: &str) -> io::Result<Line> {
        state::make_private_dir(&state::lines_dir())?;
        sweep();
        let file = OpenOptions::new().create_new(true).read(true).write(true).mode(0o600).open(path(id)?)?;
        let mut line = Line { file: Some(file), ..Line::default() };
        line.save()?;
        Ok(line)
    }

    /// `None` once the line is over.
    pub fn open(id: &str) -> Option<Line> {
        let mut file = OpenOptions::new().read(true).write(true).open(path(id).ok()?).ok()?;
        let mut text = String::new();
        file.lock_shared().ok()?;
        let read = file.read_to_string(&mut text);
        let _ = file.unlock();
        read.ok()?;
        let mut line: Line = serde_json::from_str(&text).unwrap_or_default();
        line.file = Some(file);
        Some(line)
    }

    pub fn save(&mut self) -> io::Result<()> {
        let bytes = serde_json::to_vec(self)?;
        let file = self.file.as_mut().expect("an open line has its file");
        file.lock()?;
        let written = file.rewind().and_then(|_| file.set_len(0)).and_then(|_| file.write_all(&bytes));
        file.unlock()?;
        written
    }

    /// Reads and deletes it.
    pub fn end(id: &str) -> Option<Line> {
        let line = Line::open(id);
        let _ = path(id).and_then(fs::remove_file);
        line
    }

    pub fn suggested(&self) -> impl Iterator<Item = &Clean> {
        self.turns.iter().flat_map(|t| match t {
            Turn::Asked { suggested, .. } => suggested.as_slice(),
            _ => &[],
        })
    }
}

/// Files left by shells that were killed.
fn sweep() {
    let old = |t: SystemTime| t.elapsed().is_ok_and(|age| age > STALE);
    for entry in fs::read_dir(state::lines_dir()).into_iter().flatten().flatten() {
        if entry.metadata().and_then(|m| m.modified()).is_ok_and(old) {
            let _ = fs::remove_file(entry.path());
        }
    }
}
