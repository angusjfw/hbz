//! tmux is both the switch target and the liveness signal for a session.
//! Short-lived CLI calls, as in the status CLI.

use std::collections::{HashMap, HashSet};

pub struct Pane {
    pub id: String,
    pub pid: u32,
    pub command: String,
    pub title: String,
}

pub enum Panes {
    /// What's running in the session's panes.
    Commands(Vec<Pane>),
    /// tmux has no such session (or no server at all).
    Missing,
    /// tmux itself wouldn't run.
    Unavailable,
}

fn parse_pane_line(line: &str) -> Option<Pane> {
    let mut parts = line.splitn(4, '\t');
    let id = parts.next()?.trim().to_string();
    let pid = parts.next()?.trim().parse().ok()?;
    let command = parts.next()?.trim().to_string();
    let title = parts.next().unwrap_or("").trim().to_string();
    Some(Pane { id, pid, command, title })
}

pub fn pane_commands(session: &str) -> Panes {
    let out = crate::wsl::command("tmux")
        .args([
            "list-panes",
            "-s",
            "-t",
            &format!("={session}"),
            "-F",
            "#{pane_id}\t#{pane_pid}\t#{pane_current_command}\t#{pane_title}",
        ])
        .output();
    match out {
        Ok(out) if out.status.success() => Panes::Commands(
            String::from_utf8_lossy(&out.stdout)
                .lines()
                .filter_map(parse_pane_line)
                .collect(),
        ),
        Ok(_) => Panes::Missing,
        Err(_) => Panes::Unavailable,
    }
}

/// Whether an agy or other agent runs as a direct child of these panes. A
/// wrapper shell keeps the pane's foreground process group, so tmux
/// names the shell (amx runs agents under `/bin/sh`, which is bash on
/// macOS) and the agent only shows up as its child.
pub fn agent_child_kinds(panes: &[Pane]) -> (bool, bool) {
    let Ok(out) = crate::wsl::command("ps")
        .args(["-A", "-o", "ppid=,comm="])
        .output()
    else {
        return (false, false);
    };
    let pids: HashSet<u32> = panes.iter().map(|p| p.pid).collect();
    let mut has_agy = false;
    let mut has_other = false;
    for cmd in child_commands(&String::from_utf8_lossy(&out.stdout), &pids) {
        if cmd == "agy" {
            has_agy = true;
        } else if looks_like_claude(cmd) {
            has_other = true;
        }
    }
    (has_agy, has_other)
}

/// Antigravity CLI prepends `⚑ 1 needs you` / `⚑ <n> need you` to the
/// pane title while waiting on approval, a question, or a subagent prompt.
pub fn agy_needs_input(title: &str) -> bool {
    let Some(rest) = title.strip_prefix("⚑ ") else {
        return false;
    };
    let digits_end = rest.bytes().take_while(|b| b.is_ascii_digit()).count();
    if digits_end == 0 || rest[..digits_end].parse::<u32>().unwrap_or(0) == 0 {
        return false;
    }
    let after = &rest[digits_end..];
    after.starts_with(" needs you") || after.starts_with(" need you")
}

/// Commands of the children of `pids` in a `ps -o ppid=,comm=` listing,
/// as bare names: macOS gives `comm` as a path when the process ran by one.
fn child_commands<'a>(listing: &'a str, pids: &'a HashSet<u32>) -> impl Iterator<Item = &'a str> {
    listing.lines().filter_map(move |line| {
        let (ppid, comm) = line.trim().split_once(char::is_whitespace)?;
        pids.contains(&ppid.parse().ok()?)
            .then(|| comm.trim().rsplit('/').next().unwrap_or(""))
    })
}

/// Session name to creation order. tmux session ids increment, so this is
/// the order the switcher lists them in.
pub fn creation_order() -> HashMap<String, u32> {
    let Ok(out) = crate::wsl::command("tmux")
        .args(["list-sessions", "-F", "#{session_id} #{session_name}"])
        .output()
    else {
        return HashMap::new();
    };
    String::from_utf8_lossy(&out.stdout)
        .lines()
        .filter_map(|line| {
            let (id, name) = line.split_once(' ')?;
            Some((name.to_string(), id.trim_start_matches('$').parse().ok()?))
        })
        .collect()
}

/// The most recently active attached client, which is the one a switch
/// should move. `switch-client` needs it named explicitly.
pub fn latest_client() -> Option<String> {
    let out = crate::wsl::command("tmux")
        .args(["list-clients", "-F", "#{client_activity} #{client_tty}"])
        .output()
        .ok()?;
    String::from_utf8_lossy(&out.stdout)
        .lines()
        .filter_map(|line| line.split_once(' '))
        .max_by_key(|(activity, _)| activity.parse::<u64>().unwrap_or(0))
        .map(|(_, tty)| tty.to_string())
}

/// Point `client` at `session`. Best-effort and unchecked: a switch can
/// be accepted and still not land, so the caller confirms with
/// `client_session` (see `input`).
pub fn switch_client(client: &str, session: &str) {
    let _ = crate::wsl::command("tmux")
        .args(["switch-client", "-c", client, "-t", &format!("={session}")])
        .status();
}

/// The session the client on `tty` is showing, as tmux lists it. None
/// when it lists none there — a suspended client never appears, which is
/// exactly what makes it worth asking.
pub fn client_session(tty: &str) -> Option<String> {
    let out = crate::wsl::command("tmux")
        .args(["list-clients", "-F", "#{client_tty} #{client_session}"])
        .output()
        .ok()?;
    String::from_utf8_lossy(&out.stdout)
        .lines()
        .filter_map(|line| line.split_once(' '))
        .find(|&(listed, _)| listed == tty)
        .map(|(_, session)| session.to_string())
}

/// Sessions an attached client is currently looking at.
pub fn focused_sessions() -> HashSet<String> {
    let Ok(out) = crate::wsl::command("tmux")
        .args(["list-clients", "-F", "#{client_session}"])
        .output()
    else {
        return HashSet::new();
    };
    String::from_utf8_lossy(&out.stdout)
        .split_whitespace()
        .map(str::to_string)
        .collect()
}

/// Agent panes report the CLI's version string (e.g. "2.1.220") as
/// pane_current_command; claude, node, pi and agy are the named fallbacks.
pub fn looks_like_claude(cmd: &str) -> bool {
    if cmd == "claude" || cmd == "node" || cmd == "pi" || cmd == "agy" {
        return true;
    }
    let mut parts = cmd.split('.');
    let version = (0..3).all(|_| {
        parts
            .next()
            .is_some_and(|p| !p.is_empty() && p.bytes().all(|b| b.is_ascii_digit()))
    });
    version && parts.next().is_none()
}

#[cfg(test)]
mod tests {
    use super::{agy_needs_input, child_commands, looks_like_claude, parse_pane_line};
    use std::collections::HashSet;

    #[test]
    fn agents_are_found_under_a_wrapper_shell() {
        let listing =
            "    1 /sbin/launchd\n62349 claude\n62349 /opt/homebrew/bin/node\n  999 2.1.220\n";
        let pids = HashSet::from([62349]);
        let found: Vec<&str> = child_commands(listing, &pids).collect();
        assert_eq!(found, ["claude", "node"]);
        assert_eq!(child_commands(listing, &HashSet::from([7])).count(), 0);
    }

    #[test]
    fn claude_panes_are_recognised_by_command() {
        assert!(looks_like_claude("2.1.220"));
        assert!(looks_like_claude("claude"));
        assert!(looks_like_claude("node"));
        assert!(looks_like_claude("pi"));
        assert!(looks_like_claude("agy"));
        assert!(!looks_like_claude("agy-helper"));
        assert!(!looks_like_claude("zsh"));
        assert!(!looks_like_claude("pico"));
        assert!(!looks_like_claude("2.1"));
        assert!(!looks_like_claude("2.1.220.1"));
        assert!(!looks_like_claude("2.1.x"));
        assert!(!looks_like_claude(""));
    }

    #[test]
    fn agy_waiting_title_is_recognised() {
        assert!(agy_needs_input(
            "⚑ 1 needs you · Antigravity CLI · Set up WSL journal workspace"
        ));
        assert!(agy_needs_input("⚑ 1 needs you"));
        assert!(agy_needs_input("⚑ 2 need you · Antigravity CLI · Review"));
        assert!(agy_needs_input("⚑ 12 need you"));
        assert!(!agy_needs_input("Antigravity CLI · Fix needs you bug"));
        assert!(!agy_needs_input("⚑ 0 needs you"));
        assert!(!agy_needs_input("⚑ needs you"));
        assert!(!agy_needs_input(""));
    }

    #[test]
    fn pane_lines_preserve_spaces_in_title() {
        let pane = parse_pane_line("%1\t58037\tagy\t⚑ 1 needs you · Antigravity CLI").unwrap();
        assert_eq!(pane.id, "%1");
        assert_eq!(pane.pid, 58037);
        assert_eq!(pane.command, "agy");
        assert_eq!(pane.title, "⚑ 1 needs you · Antigravity CLI");
    }
}
