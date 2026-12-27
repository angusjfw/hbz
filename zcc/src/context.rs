//! What the shell sends with a request, and the context gathered around it.

use crate::{
    clean::Clean,
    config::Config,
    history, lookup,
    notes::Notes,
    panes,
    perms::{Access, Perms, Source, canonical},
    repo,
};
use std::{
    cell::OnceCell,
    io::Read,
    path::{Path, PathBuf},
};

#[derive(Default, Debug)]
pub struct Request {
    pub line: String,
    pub cwd: PathBuf,
    pub buffer: String,
    /// The last suggestion taken with Tab.
    pub accepted: String,
    pub histfile: PathBuf,
    pub pane: String,
    pub delay_ms: u64,
    /// Asked for others after seeing them all.
    pub more: bool,
    /// Deep mode: use `models.deep`.
    pub deep: bool,
    /// Background refine: solve fresh with `models.deep` and return only new suggestions.
    pub refine: bool,
    /// What this shell ran, as its exit status, a tab and the command.
    pub recent: Vec<String>,
    /// Commands kept out of history, to be cut from the pane's text.
    pub hidden: Vec<String>,
    /// Whether the assistant's own history may be used.
    pub own: bool,
    /// Whether the current pane may be read.
    pub current_pane: bool,
    entries: [OnceCell<Vec<String>>; 2],
}

/// NUL-terminated `key=value` fields.
pub fn fields(mut input: impl Read) -> std::io::Result<Vec<(String, String)>> {
    let mut bytes = Vec::new();
    input.read_to_end(&mut bytes)?;
    Ok(String::from_utf8_lossy(&bytes)
        .split_terminator('\0')
        .filter_map(|f| f.split_once('='))
        .map(|(k, v)| (k.to_string(), v.to_string()))
        .collect())
}

impl Request {
    pub fn read(input: impl Read) -> std::io::Result<Request> {
        let mut r = Request::default();
        for (key, value) in fields(input)? {
            match key.as_str() {
                "line" => r.line = value,
                "cwd" => r.cwd = value.into(),
                "buffer" => r.buffer = value,
                "accepted" => r.accepted = value,
                "histfile" => r.histfile = value.into(),
                "pane" => r.pane = value,
                "delay" => r.delay_ms = value.parse().unwrap_or(0),
                "more" => r.more = value == "1",
                "deep" => r.deep = value == "1",
                "refine" => r.refine = value == "1",
                "recent" => r.recent.push(value),
                "hidden" => r.hidden.push(value),
                _ => {}
            }
        }
        Ok(r)
    }

    /// Commands to search: the assistant's own, and the shell's if allowed.
    pub fn history(&self, global: bool) -> &[String] {
        self.entries[usize::from(global)].get_or_init(|| {
            let own = if self.own { history::own() } else { Vec::new() };
            let mut all: Vec<String> = own.into_iter().map(|u| u.ran.into()).collect();
            if global {
                all.extend(history::read_zsh(&self.histfile).unwrap_or_default());
            }
            all.retain(|c| !self.hidden.contains(c));
            all
        })
    }
}

const PANE_LINES: usize = 60;
const AGENT_LINES: usize = 80;

/// Everything about the line that doesn't change while it is typed.
pub fn gather(request: &Request, config: &Config, perms: &Perms) -> Clean {
    let mut out = Clean::default();
    section(&mut out, "machine", &Clean::new(&machine()));
    section(&mut out, "directory", &Clean::new(&directory(request, config, perms)));
    if config.context.notes {
        let all = Notes::load();
        let picked = all.pick(&canonical(&request.cwd), &request.buffer);
        let mut text = Clean::default();
        for note in &picked {
            text.push_fixed("- ");
            text.push(&note.text);
            text.push_fixed("\n");
        }
        section(&mut out, "notes", &text);
        Notes::touch(&picked.iter().map(|n| n.id).collect::<Vec<_>>());
    }
    if config.context.current_pane {
        let ran: Vec<String> = request
            .recent
            .iter()
            .filter_map(|r| r.split_once('\t'))
            .map(|(status, command)| match status {
                "0" => command.to_string(),
                _ => format!("{command}   # failed, exit status {status}"),
            })
            .collect();
        section(&mut out, "recent-commands", &Clean::new(&ran.join("\n")).tail(3_000));
        if let Some(text) = panes::current(&request.pane, PANE_LINES, 6_000, &request.buffer, &request.hidden) {
            section(&mut out, "this-pane", &text);
        }
    }
    if perms.check(&Source::OtherPanes) == Access::Yes {
        other_panes(&mut out, request);
    }
    // So the model can say that this is why it doesn't know.
    for (source, what) in [
        (Source::OtherPanes, "The user has not allowed reading other tmux panes.\n"),
        (Source::GlobalHistory, "The user has not allowed searching their shell history.\n"),
    ] {
        if perms.check(&source) == Access::No {
            out.push_fixed(what);
        }
    }
    out
}

fn section(out: &mut Clean, name: &'static str, text: &Clean) {
    if text.is_empty() {
        return;
    }
    out.push_fixed("<");
    out.push_fixed(name);
    out.push_fixed(">\n");
    out.push(text);
    out.push_fixed("\n</");
    out.push_fixed(name);
    out.push_fixed(">\n");
}

fn machine() -> String {
    let os = match std::env::consts::OS {
        "macos" => "macOS, with the BSD versions of sed, date, stat, find and so on, not the GNU ones",
        "linux" => "Linux, with the GNU versions of sed, date, stat, find and so on",
        other => other,
    };
    const TOOLS: [&str; 44] = [
        "ag", "bat", "brew", "bun", "cargo", "code", "docker", "eza", "fd", "fzf", "gdate", "gh", "git", "go", "gsed",
        "http", "hx", "java", "jq", "just", "kubectl", "make", "mix", "node", "npm", "nvim", "pnpm", "podman",
        "psql", "python3", "redis-cli", "rg", "rsync", "ruby", "sqlite3", "terraform", "tmux", "tree", "uv", "vim",
        "wget", "yarn", "yq", "zoxide",
    ];
    let path = std::env::var_os("PATH").unwrap_or_default();
    let dirs: Vec<PathBuf> = std::env::split_paths(&path).collect();
    let (found, missing): (Vec<&str>, Vec<&str>) =
        TOOLS.into_iter().partition(|t| dirs.iter().any(|d| d.join(t).is_file()));
    let editor = std::env::var("EDITOR").map(|e| format!("\nEditor: {e}")).unwrap_or_default();
    format!(
        "{os}\nShell: zsh\nInstalled, among others: {}\nMissing: {}{editor}",
        found.join(" "),
        missing.join(" ")
    )
}

fn directory(request: &Request, config: &Config, perms: &Perms) -> String {
    let cwd = canonical(&request.cwd);
    let at = format!("Working directory: {}", repo::tilde(&cwd));
    match perms.directory(&cwd).0 {
        Access::Yes => {}
        Access::No => return format!("{at}\nThe user has not allowed reading files here."),
        Access::Ask => return format!("{at}\nFiles here are not shown. Looking something up will ask the user first."),
    }
    let mut parts = vec![at];
    if config.context.git {
        parts.extend(git(&cwd, perms));
    }
    parts.push(format!("Files here:\n{}", shortened(&lookup::list(&cwd), 80)));
    parts.join("\n")
}

fn git(cwd: &Path, perms: &Perms) -> Option<String> {
    let top = repo::top(cwd)?;
    // Only one directory of the repository may have been allowed.
    let whole = perms.directory(&top).0 == Access::Yes;
    let tops = repo::places(&top);
    let hidden: Vec<String> = perms
        .kept_out()
        .iter()
        .flat_map(|dir| tops.iter().filter_map(|(top, _)| dir.strip_prefix(top).ok()))
        .map(|dir| format!(":(top,exclude,literal){}", dir.display()))
        .collect();
    let mut allowed = vec!["--", if whole { ":/" } else { "." }];
    allowed.extend(hidden.iter().map(String::as_str));
    let status = repo::status(cwd, &allowed)?;
    let mut text = format!("git status:\n{}", shortened(status.trim_end(), 25));
    // Naming paths leaves merges out of the log, so only if some have to be.
    let paths = if whole && hidden.is_empty() { &[] } else { allowed.as_slice() };
    if let Some(log) = repo::git(cwd, &[&["log", "-5", "--format=%h %s"], paths].concat()) {
        text.push_str(&format!("\nLast commits:\n{}", log.trim_end()));
    }
    let branches = ["branch", "--sort=-committerdate", "--format=%(refname:short)"];
    if let Some(branches) = whole.then(|| repo::git(cwd, &branches)).flatten() {
        text.push_str(&format!("\nBranches, newest first:\n{}", shortened(branches.trim_end(), 15)));
    }
    if top != *cwd {
        text.push_str(&format!("\nTop of the repository: {}", repo::tilde(&top)));
    }
    Some(text)
}

fn shortened(text: &str, max: usize) -> String {
    let count = text.lines().count();
    let mut lines: Vec<&str> = text.lines().take(max).collect();
    let more = format!("... and {} more", count.saturating_sub(max));
    if count > max {
        lines.push(&more);
    }
    lines.join("\n")
}

/// The panes nearby, and what the closest agents last said. Other panes' text
/// is left for the model to ask for.
fn other_panes(out: &mut Clean, request: &Request) {
    let panes = panes::others(&request.pane);
    let list: Vec<String> = panes
        .iter()
        .take(15)
        .map(|p| {
            let kind = if p.agent { " (an AI agent)" } else { "" };
            format!("{}  window {}:{}  {}{kind}  in {}", p.id, p.session, p.window, p.command, repo::tilde(Path::new(&p.dir)))
        })
        .collect();
    section(out, "other-panes", &Clean::new(&list.join("\n")));
    for pane in panes.iter().filter(|p| p.agent).take(2) {
        if let Some(text) = panes::text(&pane.id, AGENT_LINES, 6_000, &request.hidden) {
            let mut shown = Clean::new(&format!("Agent in pane {}:\n", pane.id));
            shown.push(&text);
            section(out, "agent-pane", &shown);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_what_the_shell_sends() {
        let r = Request::read(&b"line=1-2\0buffer=a=b\nc\0recent=0\tls\0recent=1\tx\0more=1\0new=ignored\0"[..]).unwrap();
        assert_eq!((r.line.as_str(), r.buffer.as_str(), r.more), ("1-2", "a=b\nc", true));
        assert_eq!(r.recent, ["0\tls", "1\tx"]);
    }
}
