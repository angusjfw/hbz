//! tmux: the pane being typed in, and the ones around it.

use crate::clean::Clean;
use std::{
    collections::HashMap,
    process::{Command, Stdio},
};

/// Text already shown to an agent has gone to a model once, so it is offered
/// more readily than other panes' text.
const AGENTS: [&str; 9] = ["claude", "codex", "pi", "gemini", "aider", "opencode", "cursor-agent", "goose", "amp"];

#[derive(Debug, Clone)]
pub struct Pane {
    pub id: String,
    pub window: String,
    pub session: String,
    pub command: String,
    pub dir: String,
    pub agent: bool,
}

fn tmux(args: &[&str]) -> Option<String> {
    std::env::var_os("TMUX")?;
    let out = Command::new("tmux").args(args).stdin(Stdio::null()).stderr(Stdio::null()).output().ok()?;
    out.status.success().then(|| String::from_utf8_lossy(&out.stdout).into_owned())
}

/// `%` and digits, as tmux names panes. Anything else could be another target.
fn is_id(id: &str) -> bool {
    id.strip_prefix('%').is_some_and(|n| !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit()))
}

/// The other panes, nearest first: this window's, then this session's.
pub fn others(current: &str) -> Vec<Pane> {
    let format = "#{pane_id}\t#{session_name}\t#{window_index}\t#{pane_pid}\t#{pane_current_command}\t#{pane_current_path}";
    let Some(listing) = tmux(&["list-panes", "-a", "-F", format]) else { return Vec::new() };
    let children = children();
    let mut here = None;
    let mut panes = Vec::new();
    for line in listing.lines() {
        let mut fields = line.split('\t').map(str::to_string);
        let mut next = || fields.next().unwrap_or_default();
        let (id, session, window) = (next(), next(), next());
        let pid: u32 = next().parse().unwrap_or(0);
        let (mut command, dir) = (next(), next());
        // Agents are often started by a shell, or show their version as their name.
        let agent = std::iter::once(&command)
            .chain(children.get(&pid).into_iter().flatten())
            .find(|c| AGENTS.contains(&c.as_str()))
            .cloned();
        if let Some(name) = &agent {
            command = name.clone();
        }
        let pane = Pane { id, window, session, command, dir, agent: agent.is_some() };
        if pane.id == current {
            here = Some(pane);
        } else {
            panes.push(pane);
        }
    }
    let Some(here) = here else { return Vec::new() };
    panes.sort_by_key(|p| (p.session != here.session, p.session != here.session || p.window != here.window, !p.agent));
    panes
}

/// Names of each process's children, and of theirs.
fn children() -> HashMap<u32, Vec<String>> {
    let out = Command::new("ps").args(["-A", "-o", "pid=,ppid=,comm="]).stdin(Stdio::null()).output();
    let text = out.map(|o| String::from_utf8_lossy(&o.stdout).into_owned()).unwrap_or_default();
    let mut all: Vec<(u32, u32, String)> = Vec::new();
    for line in text.lines() {
        let mut parts = line.split_whitespace();
        let (Some(pid), Some(ppid)) = (parts.next(), parts.next()) else { continue };
        let (Ok(pid), Ok(ppid)) = (pid.parse(), ppid.parse()) else { continue };
        let name = parts.collect::<Vec<_>>().join(" ");
        all.push((pid, ppid, name.rsplit('/').next().unwrap_or("").to_string()));
    }
    let parents: HashMap<u32, u32> = all.iter().map(|(pid, ppid, _)| (*pid, *ppid)).collect();
    let mut map: HashMap<u32, Vec<String>> = HashMap::new();
    for (_, ppid, name) in &all {
        map.entry(*ppid).or_default().push(name.clone());
        if let Some(grandparent) = parents.get(ppid) {
            map.entry(*grandparent).or_default().push(name.clone());
        }
    }
    map
}

/// The last `lines` lines of a pane, without lines that show a hidden command.
pub fn text(id: &str, lines: usize, hidden: &[String]) -> Option<Clean> {
    if !is_id(id) {
        return None;
    }
    let raw = tmux(&["capture-pane", "-p", "-J", "-t", id, "-S", &format!("-{lines}")])?;
    Some(Clean::new(&last_lines(&without(&raw, hidden), lines)))
}

/// The current pane, up to the prompt that is being typed at.
pub fn current(id: &str, lines: usize, typed: &str, hidden: &[String]) -> Option<Clean> {
    if !is_id(id) {
        return None;
    }
    let raw = tmux(&["capture-pane", "-p", "-J", "-t", id, "-S", &format!("-{lines}")])?;
    let cut = before_prompt(&raw, typed);
    Some(Clean::new(&last_lines(&without(cut, hidden), lines)))
}

/// Everything above the line being typed, which is the last one that has the
/// start of the typed text in it. Ghost text follows it and goes too.
fn before_prompt<'a>(screen: &'a str, typed: &str) -> &'a str {
    let first = typed.lines().next().unwrap_or("").trim();
    let start: String = first.chars().take(20).collect();
    let screen = screen.trim_end();
    let line_at = |i: usize| screen[..i].rfind('\n').map_or(0, |n| n + 1);
    match (!start.is_empty()).then(|| screen.rfind(&start)).flatten() {
        Some(i) => &screen[..line_at(i)],
        None => &screen[..line_at(screen.len())],
    }
}

fn without(text: &str, hidden: &[String]) -> String {
    let parts: Vec<&str> = hidden.iter().flat_map(|h| h.lines()).map(str::trim).filter(|l| l.len() > 1).collect();
    text.lines().filter(|line| !parts.iter().any(|p| line.contains(p))).collect::<Vec<_>>().join("\n")
}

fn last_lines(text: &str, max: usize) -> String {
    let lines: Vec<&str> = text.trim_end().lines().map(str::trim_end).collect();
    let mut out: Vec<&str> = Vec::new();
    for line in &lines[lines.len().saturating_sub(max)..] {
        // Runs of blank lines are screen layout, not content.
        if !(line.is_empty() && out.last().is_none_or(|l| l.is_empty())) {
            out.push(line);
        }
    }
    out.join("\n")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_line_being_typed_and_its_ghost_text_are_left_out() {
        let screen = "~/shop\n> npm test\nfailed\n~/shop\n> npm t  * thinking\n\n\n";
        assert_eq!(before_prompt(screen, "npm t"), "~/shop\n> npm test\nfailed\n~/shop\n");
        assert_eq!(before_prompt("a\nb\n> ", ""), "a\nb\n");
        assert_eq!(before_prompt("one line", "x"), "");
    }

    #[test]
    fn hidden_commands_are_cut() {
        let screen = "> echo open\nopen\n> echo quiet --now\nquiet\n";
        assert_eq!(without(screen, &["echo quiet --now".into()]), "> echo open\nopen\nquiet");
        assert_eq!(without("a\nfor i in x\ndo y\nb", &["for i in x\ndo y".into()]), "a\nb");
    }

    #[test]
    fn only_pane_ids_are_targets() {
        assert!(is_id("%12"));
        for id in ["", "%", "12", "%1;kill-server", "main:1", "%1 "] {
            assert!(!is_id(id), "{id}");
        }
    }
}
