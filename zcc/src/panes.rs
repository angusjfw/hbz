//! tmux: the pane being typed in, and the ones around it.

use crate::clean::Clean;
use regex::RegexBuilder;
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

/// What part of a pane to return for a lookup.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Query {
    Tail,
    Range(usize, Option<usize>),
    Search(String),
}

/// Parses `"%3"`, `"%3:start-end"`, `"%3:start"`, `"%3 /pattern"`, or `"this..."`.
pub fn parse_spec(raw: &str) -> (String, Query) {
    let raw = raw.trim();
    if let Some((target, rest)) = raw.split_once(char::is_whitespace) {
        let query = rest.trim();
        let query = query.strip_prefix('/').unwrap_or(query).trim();
        if !query.is_empty() {
            return (target.to_string(), Query::Search(query.to_string()));
        }
        return (target.to_string(), Query::Tail);
    }
    if let Some((target, range)) = raw.rsplit_once(':')
        && let Some((start, end)) = parse_range(range)
    {
        return (target.to_string(), Query::Range(start, end));
    }
    (raw.to_string(), Query::Tail)
}

pub fn parse_range(spec: &str) -> Option<(usize, Option<usize>)> {
    if let Some((a, b)) = spec.split_once('-') {
        let start: usize = a.parse().ok()?;
        let end: usize = b.parse().ok()?;
        (start >= 1 && end >= start).then_some((start, Some(end)))
    } else {
        let start: usize = spec.parse().ok()?;
        (start >= 1).then_some((start, None))
    }
}

/// The last `lines` lines of a pane, without lines that show a hidden command.
pub fn text(id: &str, lines: usize, max_bytes: usize, hidden: &[String]) -> Option<Clean> {
    let all = capture_other(id, hidden)?;
    Some(format_tail(&all, lines, max_bytes, false))
}

/// The current pane, up to the prompt that is being typed at.
pub fn current(id: &str, lines: usize, max_bytes: usize, typed: &str, hidden: &[String]) -> Option<Clean> {
    let all = capture_current(id, typed, hidden)?;
    Some(format_tail(&all, lines, max_bytes, false))
}

/// A pane lookup: tail, line range, or pattern search.
pub fn lookup(
    id: &str,
    query: &Query,
    max_lines: usize,
    max_bytes: usize,
    current_typed: Option<&str>,
    hidden: &[String],
) -> Option<Clean> {
    let all = match current_typed {
        Some(typed) => capture_current(id, typed, hidden)?,
        None => capture_other(id, hidden)?,
    };
    if all.is_empty() {
        return Some(Clean::fixed("(empty pane)"));
    }
    Some(match query {
        Query::Tail => format_tail(&all, max_lines, max_bytes, true),
        Query::Range(start, end) => format_range(&all, *start, *end, max_bytes),
        Query::Search(pattern) => format_search(&all, pattern, max_bytes),
    })
}

fn capture_other(id: &str, hidden: &[String]) -> Option<Vec<String>> {
    if !is_id(id) {
        return None;
    }
    let raw = tmux(&["capture-pane", "-p", "-J", "-t", id, "-S", "-"])?;
    Some(clean_lines(&without(&raw, hidden)))
}

fn capture_current(id: &str, typed: &str, hidden: &[String]) -> Option<Vec<String>> {
    if !is_id(id) {
        return None;
    }
    let raw = tmux(&["capture-pane", "-p", "-J", "-t", id, "-S", "-"])?;
    let cut = before_prompt(&raw, typed);
    Some(clean_lines(&without(cut, hidden)))
}

fn clean_lines(text: &str) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for line in text.trim_end().lines().map(str::trim_end) {
        // Runs of blank lines are screen layout, not content.
        if !(line.is_empty() && out.last().is_none_or(|l| l.is_empty())) {
            out.push(line.to_string());
        }
    }
    out
}

fn format_tail(lines: &[String], max_lines: usize, max_bytes: usize, numbered: bool) -> Clean {
    if lines.is_empty() {
        return Clean::default();
    }
    let total = lines.len();
    let limit_start = total.saturating_sub(max_lines);
    let mut taken: Vec<String> = Vec::new();
    let mut bytes = 0usize;
    let mut cut_line = false;
    for idx in (limit_start..total).rev() {
        let formatted = if numbered { format!("{}: {}", idx + 1, lines[idx]) } else { lines[idx].clone() };
        let add = formatted.len() + usize::from(!taken.is_empty());
        if !taken.is_empty() && bytes + add > max_bytes {
            break;
        }
        if formatted.len() > max_bytes {
            let mut start = formatted.len() - max_bytes;
            while !formatted.is_char_boundary(start) {
                start += 1;
            }
            taken.push(formatted[start..].to_string());
            cut_line = true;
            break;
        }
        bytes += add;
        taken.push(formatted);
    }
    taken.reverse();
    let shown_start = total - taken.len() + 1;
    let mut out = taken.join("\n");
    if shown_start > 1 || cut_line {
        out = format!("... lines {shown_start}-{total} of {total}\n{out}");
    }
    Clean::new(&out)
}

fn format_range(lines: &[String], start: usize, end: Option<usize>, max_bytes: usize) -> Clean {
    let total = lines.len();
    let start = start.max(1);
    if start > total {
        return Clean::new(&format!("pane has only {total} lines"));
    }
    let want_end = end.unwrap_or(total).min(total);
    let mut out: Vec<String> = Vec::new();
    let mut bytes = 0usize;
    let mut cut_line = false;
    for n in start..=want_end {
        let formatted = format!("{n}: {}", lines[n - 1]);
        let add = formatted.len() + usize::from(!out.is_empty());
        if !out.is_empty() && bytes + add > max_bytes {
            break;
        }
        if formatted.len() > max_bytes {
            let mut cut = max_bytes;
            while !formatted.is_char_boundary(cut) {
                cut -= 1;
            }
            out.push(formatted[..cut].to_string());
            cut_line = true;
            break;
        }
        bytes += add;
        out.push(formatted);
    }
    let shown_end = start + out.len() - 1;
    let mut text = out.join("\n");
    if start > 1 || shown_end < total || cut_line {
        text.push_str(&format!("\n... lines {start}-{shown_end} of {total}"));
    }
    Clean::new(&text)
}

fn format_search(lines: &[String], pattern: &str, max_bytes: usize) -> Clean {
    const MAX_MATCHES: usize = 60;
    const CONTEXT: usize = 2;
    let re = RegexBuilder::new(pattern)
        .case_insensitive(true)
        .size_limit(1 << 20)
        .build()
        .or_else(|_| RegexBuilder::new(&regex::escape(pattern)).case_insensitive(true).build())
        .expect("escaped regex is valid");
    let total = lines.len();
    let mut matched: Vec<usize> = Vec::new();
    let mut more_matches = false;
    for (i, line) in lines.iter().enumerate() {
        if re.is_match(line) {
            if matched.len() >= MAX_MATCHES {
                more_matches = true;
                break;
            }
            matched.push(i);
        }
    }
    if matched.is_empty() {
        return Clean::fixed("nothing matches");
    }
    let mut hunks: Vec<(usize, usize)> = Vec::new();
    for i in matched {
        let lo = i.saturating_sub(CONTEXT);
        let hi = (i + CONTEXT).min(total - 1);
        match hunks.last_mut() {
            Some(last) if lo <= last.1 + 1 => last.1 = last.1.max(hi),
            _ => hunks.push((lo, hi)),
        }
    }
    let mut out: Vec<String> = Vec::new();
    let mut bytes = 0usize;
    let mut cut_bytes = false;
    'outer: for (h, (lo, hi)) in hunks.iter().enumerate() {
        if h > 0 {
            if bytes + 3 > max_bytes {
                cut_bytes = true;
                break;
            }
            out.push("--".into());
            bytes += 3;
        }
        for idx in *lo..=*hi {
            let formatted = format!("{}: {}", idx + 1, lines[idx]);
            let add = formatted.len() + usize::from(!out.is_empty());
            if !out.is_empty() && bytes + add > max_bytes {
                cut_bytes = true;
                break 'outer;
            }
            if formatted.len() > max_bytes {
                let mut cut = max_bytes;
                while !formatted.is_char_boundary(cut) {
                    cut -= 1;
                }
                out.push(formatted[..cut].to_string());
                cut_bytes = true;
                break 'outer;
            }
            bytes += add;
            out.push(formatted);
        }
    }
    if cut_bytes {
        out.push(format!("... cut off at {max_bytes} bytes (of {total} lines)"));
    } else if more_matches {
        out.push(format!("... stopped at {MAX_MATCHES} matches (of {total} lines)"));
    }
    Clean::new(&out.join("\n"))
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

    #[test]
    fn pane_specs_parse_tail_range_and_search() {
        assert_eq!(parse_spec("%3"), ("%3".into(), Query::Tail));
        assert_eq!(parse_spec("this"), ("this".into(), Query::Tail));
        assert_eq!(parse_spec("%3:10-40"), ("%3".into(), Query::Range(10, Some(40))));
        assert_eq!(parse_spec("this:25"), ("this".into(), Query::Range(25, None)));
        assert_eq!(parse_spec("%3 /ERROR|WARN"), ("%3".into(), Query::Search("ERROR|WARN".into())));
        assert_eq!(parse_spec("this /health check"), ("this".into(), Query::Search("health check".into())));
        assert_eq!(parse_spec("%3 traceback"), ("%3".into(), Query::Search("traceback".into())));
    }

    #[test]
    fn pane_formatting_reports_truncation_ranges_and_search() {
        let lines: Vec<String> = (1..=10).map(|i| format!("line-{i}")).collect();
        let short = format_tail(&lines, 20, 1000, false);
        assert!(!short.as_str().contains("... lines"));
        let cut = format_tail(&lines, 3, 1000, true);
        assert!(cut.as_str().starts_with("... lines 8-10 of 10\n8: line-8"));
        let rng = format_range(&lines, 3, Some(5), 1000);
        assert_eq!(rng.as_str(), "3: line-3\n4: line-4\n5: line-5\n... lines 3-5 of 10");
        assert_eq!(format_range(&lines, 20, None, 1000).as_str(), "pane has only 10 lines");
        let found = format_search(&lines, "line-5", 1000);
        assert_eq!(found.as_str(), "3: line-3\n4: line-4\n5: line-5\n6: line-6\n7: line-7");
        let two = format_search(&lines, "line-(1|10)$", 1000);
        assert!(two.as_str().contains("\n--\n"));
        assert_eq!(format_search(&lines, "[invalid", 1000).as_str(), "nothing matches");
    }
}
