//! The commands people type, to see and change what is kept.

use crate::{
    clean::Clean,
    config::{Config, Policy},
    finish::{Entry, Paused, log_file},
    history,
    line::Turn,
    notes,
    perms::{Answer, Remembered, Source, canonical},
    repo, state,
};
use clap::{Subcommand, ValueEnum};
use std::path::PathBuf;

#[derive(Subcommand)]
pub enum Notes {
    /// Add a note
    Add {
        /// Only for this project
        #[arg(long)]
        here: bool,
        text: String,
    },
    /// Change a note's text
    Edit { id: u32, text: String },
    /// Remove a note
    Rm { id: u32 },
}

#[derive(Subcommand)]
pub enum Permissions {
    /// Answer a question in advance: `other-panes`, `global-history` or `dir:PATH`
    Set { what: String, answer: Remember },
    /// Forget an answer, so it is asked again
    Forget { what: String },
}

#[derive(Clone, Copy, ValueEnum)]
pub enum Remember {
    Always,
    Never,
}

#[derive(Clone, Copy, ValueEnum)]
pub enum Switch {
    On,
    Off,
}

#[derive(Subcommand)]
pub enum History {
    /// Delete it, and the log
    Clear,
}

fn here() -> PathBuf {
    repo::root(&std::env::current_dir().unwrap_or_default())
}

fn failed(e: std::io::Error) -> String {
    format!("can't change it: {e}")
}

pub fn notes(action: Option<Notes>) -> Result<(), String> {
    use notes::Notes as All;
    match action {
        None => {
            let all = All::load();
            for note in &all.notes {
                let place = note.dir.as_ref().map(|d| format!("  [{}]", repo::tilde(d))).unwrap_or_default();
                println!("{:>3}  {}{place}", note.id, note.text);
                if note.learned {
                    println!("     learned: {}", note.from);
                }
            }
            if all.notes.is_empty() {
                println!("no notes");
            }
            Ok(())
        }
        Some(Notes::Add { here: only_here, text }) => {
            let id = All::change(|all| {
                all.add(only_here.then(here), Clean::new(text.trim()), Clean::fixed("added by hand"), false)
            });
            println!("added {}", id.map_err(failed)?);
            Ok(())
        }
        Some(Notes::Edit { id, text }) => {
            let found = All::change(|all| match all.notes.iter_mut().find(|n| n.id == id) {
                Some(note) => {
                    // Now the user's own words, so it is kept however rarely used.
                    note.text = Clean::new(text.trim());
                    note.learned = false;
                    true
                }
                None => false,
            });
            found.map_err(failed)?.then_some(()).ok_or(format!("no note {id}"))
        }
        Some(Notes::Rm { id }) => {
            let found = All::change(|all| {
                let before = all.notes.len();
                all.notes.retain(|n| n.id != id);
                all.notes.len() < before
            });
            found.map_err(failed)?.then_some(()).ok_or(format!("no note {id}"))
        }
    }
}

/// Takes `dir:.` and `dir:~/x` as well as full paths.
fn source(what: &str) -> Result<Source, String> {
    let Some(path) = what.strip_prefix("dir:") else { return what.parse() };
    let path = match path.strip_prefix('~') {
        Some(rest) => state::home().join(rest.trim_start_matches('/')),
        None => std::env::current_dir().unwrap_or_default().join(path),
    };
    Ok(Source::Dir(canonical(&path)))
}

pub fn permissions(action: Option<Permissions>) -> Result<(), String> {
    match action {
        None => {
            let context = Config::load()?.context;
            let policies = [
                ("directories", context.directories),
                ("other-panes", context.other_panes),
                ("global-history", context.global_history),
            ];
            for (name, policy) in policies.iter().filter(|(_, p)| *p != Policy::Ask) {
                println!("{:<7} {name}  (set in the config)", format!("{policy:?}").to_lowercase());
            }
            let all = Remembered::load();
            for (what, answer) in &all.0 {
                println!("{:<7} {what}", format!("{answer:?}").to_lowercase());
            }
            if all.0.is_empty() {
                println!("no answers remembered");
            }
            Ok(())
        }
        Some(Permissions::Set { what, answer }) => {
            let source = source(&what)?.to_string();
            let answer = match answer {
                Remember::Always => Answer::Always,
                Remember::Never => Answer::Never,
            };
            Remembered::change(|all| {
                all.0.insert(source, answer);
            })
            .map_err(failed)
        }
        Some(Permissions::Forget { what }) => {
            let source = source(&what)?.to_string();
            let mut found = false;
            Remembered::change(|all| found = all.0.remove(&source).is_some()).map_err(failed)?;
            found.then_some(()).ok_or(format!("no answer for {source}"))
        }
    }
}

pub fn recording(switch: Option<Switch>, session: bool) -> Result<(), String> {
    let id = std::env::var("ZCC_SESSION").unwrap_or_default();
    if session && id.is_empty() {
        return Err("--session only works in a shell set up with `zcc init zsh`".into());
    }
    let dir = here();
    if let Some(switch) = switch {
        Paused::change(|paused| match (switch, session) {
            (Switch::Off, true) => drop(paused.sessions.insert(id.clone())),
            (Switch::On, true) => drop(paused.sessions.remove(&id)),
            (Switch::Off, false) => drop(paused.dirs.insert(dir.clone())),
            (Switch::On, false) => paused.dirs.retain(|d| !dir.starts_with(d)),
        })
        .map_err(failed)?;
    }
    let paused = Paused::load();
    let record = Config::load()?.record;
    let state = if !(record.history || record.notes || record.log) {
        "off in the config"
    } else if paused.sessions.contains(&id) {
        "off in this shell"
    } else if paused.covers(&dir, "") {
        "off in this directory"
    } else {
        "on"
    };
    println!("recording is {state}");
    Ok(())
}

pub fn history(action: Option<History>) -> Result<(), String> {
    match action {
        None => {
            for used in history::own() {
                println!("{}", used.ran);
            }
            Ok(())
        }
        Some(History::Clear) => {
            history::clear_own().map_err(failed)?;
            for path in [log_file(), log_file().with_extension("old.jsonl")] {
                match std::fs::remove_file(&path) {
                    Err(e) if e.kind() != std::io::ErrorKind::NotFound => return Err(failed(e)),
                    _ => {}
                }
            }
            Ok(())
        }
    }
}

pub fn log(n: usize, json: bool) -> Result<(), String> {
    let text = std::fs::read_to_string(log_file()).unwrap_or_default();
    let lines: Vec<&str> = text.lines().collect();
    for line in &lines[lines.len().saturating_sub(n)..] {
        if json {
            println!("{line}");
        } else if let Ok(entry) = serde_json::from_str(line) {
            show(&entry);
        }
    }
    Ok(())
}

fn show(entry: &Entry) {
    println!("{}  (exit status {}, in {})", entry.ran, entry.status, entry.dir);
    for turn in &entry.turns {
        match turn {
            Turn::Asked { typed, suggested, said } => {
                println!("  typed      {typed}");
                suggested.iter().for_each(|s| println!("  suggested  {s}"));
                said.iter().for_each(|s| println!("  said       {s}"));
            }
            Turn::Took(command) => println!("  took       {command}"),
            Turn::Looked { what, .. } => println!("  looked up  {what}"),
        }
    }
    if !entry.accepted.is_empty() {
        println!("  accepted   {}", entry.accepted);
    }
    for call in &entry.calls {
        println!(
            "  {}  {:.1}s  {} tokens in ({} cached), {} out",
            call.model,
            call.ms as f64 / 1000.0,
            call.input,
            call.cached,
            call.output
        );
    }
    entry.errors.iter().for_each(|e| println!("  failed     {e}"));
    println!();
}
