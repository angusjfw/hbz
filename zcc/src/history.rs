//! Shell history, searched rather than sent, and the assistant's own history of
//! lines it was used for.

use crate::{clean::Clean, state};
use serde::{Deserialize, Serialize};
use std::{
    collections::HashSet,
    fs::File,
    io::{self, Read, Seek, SeekFrom},
    path::{Path, PathBuf},
};

/// How much of the end of the history file is looked at.
const TAIL: u64 = 4 * 1024 * 1024;
/// Longer entries are usually pasted scripts.
const LONGEST: usize = 1000;
const OWN_KEPT: usize = 2000;

/// Commands from zsh's history file, oldest first.
pub fn read_zsh(path: &Path) -> io::Result<Vec<String>> {
    let mut file = File::open(path)?;
    let len = file.metadata()?.len();
    let mut bytes = Vec::new();
    file.seek(SeekFrom::Start(len.saturating_sub(TAIL)))?;
    file.read_to_end(&mut bytes)?;
    if len > TAIL {
        // Started part way through an entry.
        let first = bytes.iter().position(|&b| b == b'\n').map_or(bytes.len(), |n| n + 1);
        bytes.drain(..first);
    }
    Ok(parse_zsh(&bytes))
}

fn parse_zsh(bytes: &[u8]) -> Vec<String> {
    let text = String::from_utf8_lossy(&unmetafy(bytes)).into_owned();
    let mut entries = Vec::new();
    let mut entry = String::new();
    for line in text.lines() {
        // A newline inside a command is written as a backslash and a newline.
        if let Some(part) = line.strip_suffix('\\') {
            entry.push_str(part);
            entry.push('\n');
            continue;
        }
        entry.push_str(line);
        let command = without_timestamp(&entry).trim();
        if !command.is_empty() && command.len() <= LONGEST {
            entries.push(command.to_string());
        }
        entry.clear();
    }
    entries
}

/// `: 1700000000:0;command` when EXTENDED_HISTORY is set.
fn without_timestamp(entry: &str) -> &str {
    entry
        .strip_prefix(": ")
        .and_then(|rest| rest.split_once(';'))
        .filter(|(stamp, _)| stamp.bytes().all(|b| b.is_ascii_digit() || b == b':'))
        .map_or(entry, |(_, command)| command)
}

/// zsh writes some bytes as 0x83 and the byte with bit 5 flipped.
fn unmetafy(bytes: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(bytes.len());
    let mut bytes = bytes.iter();
    while let Some(&b) = bytes.next() {
        match b {
            0x83 => out.extend(bytes.next().map(|b| b ^ 32)),
            _ => out.push(b),
        }
    }
    out
}

/// Words worth matching on.
pub fn words(text: &str) -> HashSet<String> {
    const COMMON: [&str; 35] = [
        "the", "a", "an", "to", "of", "in", "on", "for", "and", "or", "with", "from", "that", "this", "it", "is",
        "my", "me", "i", "all", "command", "run", "do", "how", "what", "before", "again", "last", "same", "one",
        "use", "used", "show", "please", "earlier",
    ];
    text.to_lowercase()
        .split(|c: char| !(c.is_alphanumeric() || c == '_'))
        .filter(|w| w.len() > 1 && !COMMON.contains(w))
        // So that "containers" finds "container".
        .map(|w| w.strip_suffix('s').filter(|s| s.len() > 3).unwrap_or(w).to_string())
        .collect()
}

/// The best `max` matches for `query`, best first, without repeats. A command
/// that starts the way the query does comes first, then by how many of its words
/// match, then the most recent.
pub fn search(entries: &[String], query: &str, max: usize) -> Vec<String> {
    search_with_total(entries, query, max).0
}

/// Like [`search`], and also returns the total number of unique matches.
pub fn search_with_total(entries: &[String], query: &str, max: usize) -> (Vec<String>, usize) {
    let wanted = words(query);
    let start = query.trim();
    let mut scored: Vec<(usize, usize, &String)> = entries
        .iter()
        .enumerate()
        .filter_map(|(age, entry)| {
            let lower = entry.to_lowercase();
            let matched = wanted.iter().filter(|w| lower.contains(w.as_str())).count();
            let prefix = start.len() > 1 && entry.starts_with(start) && entry != start;
            let score = matched * 2 + if prefix { 1 + wanted.len() * 2 } else { 0 };
            (score > 0).then_some((score, age, entry))
        })
        .collect();
    scored.sort_by(|a, b| (b.0, b.1).cmp(&(a.0, a.1)));
    let mut seen = HashSet::new();
    let unique: Vec<&String> = scored.into_iter().map(|(_, _, e)| e).filter(|e| seen.insert(e.as_str())).collect();
    let total = unique.len();
    (unique.into_iter().take(max).cloned().collect(), total)
}

/// A line the assistant was used for.
#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct Used {
    pub time: u64,
    pub dir: String,
    /// What was typed for the suggestion, if one was taken or shown.
    pub typed: Clean,
    pub ran: Clean,
    pub status: i32,
}

fn own_file() -> PathBuf {
    state::dir().join("history.jsonl")
}

pub fn own() -> Vec<Used> {
    let text = std::fs::read_to_string(own_file()).unwrap_or_default();
    text.lines().filter_map(|l| serde_json::from_str(l).ok()).collect()
}

/// The caller holds the state lock.
pub fn add_own(used: &Used) -> io::Result<()> {
    let mut line = serde_json::to_vec(used)?;
    line.push(b'\n');
    state::append(&own_file(), &line)?;
    let all = own();
    if all.len() > OWN_KEPT + 200 {
        let kept: Vec<String> =
            all[all.len() - OWN_KEPT..].iter().filter_map(|u| serde_json::to_string(u).ok()).collect();
        state::write(&own_file(), (kept.join("\n") + "\n").as_bytes())?;
    }
    Ok(())
}

pub fn clear_own() -> io::Result<()> {
    let _lock = state::lock()?;
    state::write(&own_file(), b"")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_both_formats_and_multi_line_entries() {
        let text = b"plain one\n: 1700000000:0;stamped two\n: 1700000001:5;for i in 1 2\\\ndo echo $i\\\ndone\n: not a stamp;x\n";
        assert_eq!(
            parse_zsh(text),
            ["plain one", "stamped two", "for i in 1 2\ndo echo $i\ndone", ": not a stamp;x"]
        );
    }

    #[test]
    fn decodes_what_zsh_escapes() {
        // "é" is C3 A9; zsh writes bytes 0x83 to 0xa2 escaped, as in "ă" (C4 83).
        assert_eq!(parse_zsh(b"echo \xc4\x83\xa3\n"), ["echo ă"]);
    }

    fn entries(list: &[&str]) -> Vec<String> {
        list.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn best_match_first_then_most_recent() {
        let h = entries(&["docker run -it alpine", "ls", "docker ps -a", "docker compose up web", "docker ps -a"]);
        assert_eq!(search(&h, "the docker command", 2), ["docker ps -a", "docker compose up web"]);
        assert_eq!(search(&h, "docker compose for web", 1), ["docker compose up web"]);
        assert_eq!(search(&h, "docker r", 1), ["docker run -it alpine"]);
        assert!(search(&h, "kubectl", 5).is_empty());
        assert!(search(&h, "", 5).is_empty());
    }
}
