//! Facts and preferences that can't be read off the machine, added by hand or
//! learned from corrections.
//!
//! A correction starts as a candidate, which nothing sees. It becomes a note once
//! it happens again or its corrected command is used again. A model then words the
//! note, in the background.

use crate::{clean::Clean, history::words, repo, state};
use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeSet,
    io,
    path::{Path, PathBuf},
};

const DAY: u64 = 24 * 60 * 60;
const NOTE_UNUSED: u64 = 90 * DAY;
const CANDIDATE_KEPT: u64 = 60 * DAY;
/// Room for notes in a prompt, in bytes.
const BUDGET: usize = 1200;

#[derive(Serialize, Deserialize, Default, Debug)]
#[serde(default)]
pub struct Notes {
    next: u32,
    pub notes: Vec<Note>,
    pub candidates: Vec<Candidate>,
}

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct Note {
    pub id: u32,
    /// The directory it applies to, with everything below. None is everywhere.
    pub dir: Option<PathBuf>,
    pub text: Clean,
    /// Where it came from.
    pub from: Clean,
    pub learned: bool,
    pub created: u64,
    pub used: u64,
}

/// Something the user ran in place of a suggestion.
#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Candidate {
    /// What kind of change it was, so the same change to another command matches.
    pub change: Clean,
    pub dir: PathBuf,
    pub typed: Clean,
    pub suggested: Clean,
    pub ran: Clean,
    pub last: u64,
}

fn file() -> PathBuf {
    state::dir().join("notes.json")
}

impl Notes {
    pub fn load() -> Notes {
        state::read_json(&file())
    }

    pub fn change<T>(edit: impl FnOnce(&mut Notes) -> T) -> io::Result<T> {
        let _lock = state::lock()?;
        let mut all = Notes::load();
        let out = edit(&mut all);
        state::write_json(&file(), &all)?;
        Ok(out)
    }

    pub fn add(&mut self, dir: Option<PathBuf>, text: Clean, from: Clean, learned: bool) -> u32 {
        self.next += 1;
        let now = state::now();
        self.notes.push(Note { id: self.next, dir, text, from, learned, created: now, used: now });
        self.next
    }

    /// The notes for a prompt: those that apply here, best match first, until the
    /// budget runs out.
    pub fn pick(&self, dir: &Path, typed: &str) -> Vec<&Note> {
        let root = repo::root(dir);
        let wanted = words(typed);
        let mut fit: Vec<(usize, &Note)> = self
            .notes
            .iter()
            .filter(|n| n.dir.as_ref().is_none_or(|d| dir.starts_with(d) || root.starts_with(d)))
            .map(|n| {
                let matched = words(n.text.as_str()).intersection(&wanted).count();
                (matched * 2 + usize::from(n.dir.is_some()), n)
            })
            .collect();
        fit.sort_by_key(|(score, n)| std::cmp::Reverse((*score, n.used, n.id)));
        let mut room = BUDGET;
        fit.into_iter()
            .map(|(_, n)| n)
            .take_while(|n| {
                let fits = n.text.as_str().len() <= room;
                room = room.saturating_sub(n.text.as_str().len());
                fits
            })
            .collect()
    }

    /// Notes one more correction. Returns it if it has now happened often enough
    /// to be worth a note.
    pub fn correct(&mut self, new: Candidate) -> Option<Candidate> {
        match self.candidates.iter().position(|c| c.change == new.change) {
            Some(i) => {
                self.candidates.remove(i);
                Some(new)
            }
            None => {
                self.candidates.push(new);
                None
            }
        }
    }

    /// A command that matches an earlier correction confirms it.
    pub fn reuse(&mut self, ran: &Clean) -> Option<Candidate> {
        let i = self.candidates.iter().position(|c| c.ran == *ran)?;
        Some(self.candidates.remove(i))
    }

    /// Records that these were used, at most once a day each.
    pub fn touch(ids: &[u32]) {
        let now = state::now();
        let stale = |n: &Note| ids.contains(&n.id) && n.used + DAY < now;
        if Notes::load().notes.iter().any(stale) {
            let _ = Notes::change(|all| {
                all.notes.iter_mut().filter(|n| stale(n)).for_each(|n| n.used = now);
            });
        }
    }

    /// Learned notes go when they haven't been used for a while; notes added by
    /// hand stay.
    pub fn expire(&mut self) {
        let now = state::now();
        self.notes.retain(|n| !n.learned || n.used + NOTE_UNUSED > now);
        self.candidates.retain(|c| c.last + CANDIDATE_KEPT > now);
    }
}

/// What kind of change turned `suggested` into `ran`: another program, other
/// options, or, failing both, that exact command.
pub fn change(suggested: &str, ran: &str) -> String {
    let (was, now) = (program(suggested), program(ran));
    if was != now {
        return format!("{was} -> {now}");
    }
    let (had, has) = (options(suggested), options(ran));
    if had == has {
        return format!("= {ran}");
    }
    let list = |a: &BTreeSet<String>, b: &BTreeSet<String>| a.difference(b).cloned().collect::<Vec<_>>().join(" ");
    format!("{was}: +[{}] -[{}]", list(&has, &had), list(&had, &has))
}

/// The command's name, with its subcommand where it has one.
fn program(command: &str) -> String {
    let mut words = command
        .split_whitespace()
        .skip_while(|w| ["sudo", "command", "env", "time", "noglob"].contains(w) || (w.contains('=') && !w.starts_with('-')));
    let name = words.next().unwrap_or("");
    let sub = words.next().filter(|w| w.chars().all(|c| c.is_ascii_lowercase() || c == '-') && !w.starts_with('-'));
    const HAVE_SUB: [&str; 15] = [
        "git", "docker", "npm", "pnpm", "yarn", "cargo", "kubectl", "brew", "gh", "go", "mix", "terraform", "podman",
        "aws", "uv",
    ];
    match sub {
        Some(sub) if HAVE_SUB.contains(&name) => format!("{name} {sub}"),
        _ => name.to_string(),
    }
}

fn options(command: &str) -> BTreeSet<String> {
    command
        .split_whitespace()
        .filter(|w| w.starts_with('-') && w.len() > 1)
        .map(|w| w.split('=').next().unwrap_or(w).to_string())
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_same_kind_of_change_matches_across_commands() {
        assert_eq!(change("find . -name '*.rs'", "fd -e rs"), change("find src -name '*.py'", "fd -e py src"));
        assert_eq!(change("git push", "git push --force-with-lease"), "git push: +[--force-with-lease] -[]");
        assert_ne!(change("git push", "git pull"), change("git push", "git push -u"));
        assert_ne!(change("cat a", "cat b"), change("cat a", "cat c"));
        assert_eq!(change("cat a", "cat b"), change("cat z", "cat b"));
    }

    fn correction(suggested: &str, ran: &str) -> Candidate {
        Candidate {
            change: Clean::new(&change(suggested, ran)),
            dir: "/p".into(),
            typed: Clean::new("x"),
            suggested: Clean::new(suggested),
            ran: Clean::new(ran),
            last: state::now(),
        }
    }

    #[test]
    fn a_correction_counts_the_second_time() {
        let mut n = Notes::default();
        assert!(n.correct(correction("find . -name '*.rs'", "fd -e rs")).is_none());
        assert!(n.correct(correction("ls", "eza")).is_none());
        assert!(n.correct(correction("find . -name '*.py'", "fd -e py")).is_some());
        assert_eq!(n.candidates.len(), 1);
    }

    #[test]
    fn using_the_corrected_command_again_counts_too() {
        let mut n = Notes::default();
        n.correct(correction("npm test", "npm run test:unit"));
        assert!(n.reuse(&Clean::new("npm run build")).is_none());
        assert!(n.reuse(&Clean::new("npm run test:unit")).is_some());
        assert!(n.candidates.is_empty());
    }

    #[test]
    fn picks_what_applies_here_within_the_budget() {
        let mut n = Notes::default();
        let c = |s: &str| Clean::new(s);
        n.add(None, c("use fd, not find"), c("you"), false);
        n.add(Some("/other".into()), c("find things elsewhere"), c("you"), false);
        n.add(Some("/p".into()), c("the staging database is on port 5433"), c("you"), false);
        for i in 0..40 {
            n.add(None, c(&format!("filler {i} {}", "x".repeat(60))), c("you"), false);
        }
        let texts = |typed: &str| -> Vec<String> {
            n.pick(Path::new("/p/src"), typed).iter().map(|n| n.text.to_string()).collect()
        };
        assert_eq!(texts("find rust files")[0], "use fd, not find");
        assert_eq!(texts("connect to staging")[0], "the staging database is on port 5433");
        assert!(!texts("find").contains(&"find things elsewhere".to_string()));
        assert!(texts("find").iter().map(String::len).sum::<usize>() <= BUDGET);
    }

    #[test]
    fn unused_learned_notes_expire() {
        let mut n = Notes::default();
        for learned in [true, false] {
            n.add(None, Clean::new("x"), Clean::new("y"), learned);
        }
        n.notes.iter_mut().for_each(|n| n.used = 0);
        n.expire();
        assert_eq!(n.notes.len(), 1);
        assert!(!n.notes[0].learned);
    }
}
