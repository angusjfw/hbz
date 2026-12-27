//! Things the model can ask to see before it answers. All of them only read, and
//! each checks permission itself.

use crate::{
    clean::Clean,
    context::Request,
    history, panes,
    perms::{Access, Perms, Source, canonical, is_sensitive},
    repo, state,
};
use regex::RegexBuilder;
use serde::{Deserialize, Serialize};
use std::{
    fs,
    io::Read,
    path::{Path, PathBuf},
    process::{Command, Stdio},
};

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
#[serde(untagged)]
pub enum Grep {
    Text(String),
    Parts {
        pattern: String,
        #[serde(default)]
        path: Option<String>,
    },
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
#[serde(rename_all = "lowercase")]
pub enum Need {
    List(String),
    Find(String),
    Grep(Grep),
    Read(String),
    History(String),
    Pane(String),
    Man(String),
}

pub enum Found {
    Text(Clean),
    /// Settle this first, then look again.
    Ask(Source),
}

const READ_BYTES: usize = 8_000;
const READ_SCAN_MAX: u64 = 2 * 1024 * 1024;
const GREP_BYTES: usize = 8_000;
const GREP_FILE_BYTES: u64 = 512 * 1024;
const GREP_MATCHES: usize = 60;
const GREP_LINE_CHARS: usize = 300;
const FIND_RESULTS: usize = 60;
const WALK_ENTRIES: usize = 20_000;
const MAN_BYTES: usize = 6_000;
const PANE_LINES: usize = 200;
const PANE_BYTES: usize = 12_000;
const ENTRIES: usize = 200;
/// Directories full of files nobody means.
const SKIP: [&str; 14] = [
    ".git", "node_modules", "target", ".venv", "venv", "__pycache__", "dist", "build", ".next", ".cache", "vendor",
    ".terraform", "_build", "deps",
];

impl Need {
    pub fn describe(&self) -> String {
        match self {
            Need::List(p) => format!("list {p}"),
            Need::Find(p) => format!("find {p}"),
            Need::Grep(Grep::Text(q)) => format!("grep {q}"),
            Need::Grep(Grep::Parts { pattern, path: Some(p) }) => format!("grep {pattern} {p}"),
            Need::Grep(Grep::Parts { pattern, path: None }) => format!("grep {pattern}"),
            Need::Read(p) => format!("read {p}"),
            Need::History(q) => format!("history {q}"),
            Need::Pane(id) => format!("pane {id}"),
            Need::Man(name) => format!("man {name}"),
        }
    }

    pub fn look(&self, request: &Request, perms: &Perms) -> Found {
        match self {
            Need::List(p) => in_directory(p, request, perms, list),
            Need::Read(p) => {
                let (raw_path, range) = split_read(p, request, perms);
                in_directory(&raw_path, request, perms, |path| read_range(path, range))
            }
            Need::Find(p) => {
                let (dir, name) = split_find(p);
                in_directory(&dir, request, perms, |path| find(path, &name, &perms.kept_out()))
            }
            Need::Grep(spec) => {
                let (pattern, dir) = match spec {
                    Grep::Parts { pattern, path } => {
                        (pattern.trim().to_string(), path.as_deref().unwrap_or(".").trim().to_string())
                    }
                    Grep::Text(raw) => split_grep(raw, request, perms),
                };
                if pattern.is_empty() {
                    return Found::Text(Clean::fixed("empty search pattern"));
                }
                in_directory(&dir, request, perms, |path| grep(path, &pattern, &perms.kept_out()))
            }
            Need::History(query) => search_history(query, request, perms),
            Need::Pane(spec) => look_pane(spec, request, perms),
            Need::Man(name) => Found::Text(man(name)),
        }
    }
}

fn look_pane(spec: &str, request: &Request, perms: &Perms) -> Found {
    let (target, query) = panes::parse_spec(spec);
    let is_current = target == "this" || (!request.pane.is_empty() && target == request.pane);
    if is_current {
        if !request.current_pane {
            return denied("reading the current tmux pane");
        }
        if request.pane.is_empty() {
            return Found::Text(Clean::fixed("no current tmux pane"));
        }
        return Found::Text(
            panes::lookup(&request.pane, &query, PANE_LINES, PANE_BYTES, Some(&request.buffer), &request.hidden)
                .unwrap_or_else(|| Clean::fixed("no such pane")),
        );
    }
    match perms.check(&Source::OtherPanes) {
        Access::Ask => Found::Ask(Source::OtherPanes),
        Access::No => denied("reading other tmux panes"),
        Access::Yes => Found::Text(
            panes::lookup(&target, &query, PANE_LINES, PANE_BYTES, None, &request.hidden)
                .unwrap_or_else(|| Clean::fixed("no such pane")),
        ),
    }
}

fn denied(what: &str) -> Found {
    Found::Text(Clean::new(&format!("not allowed: the user has denied {what}")))
}

/// Resolves the path as the shell would, following links, and only then asks
/// whether it may be read.
fn in_directory(raw: &str, request: &Request, perms: &Perms, look: impl FnOnce(&Path) -> String) -> Found {
    let path = canonical(&resolve(raw, &request.cwd));
    if is_sensitive(&path) {
        return Found::Text(Clean::fixed("not allowed: files that hold keys or credentials are never read"));
    }
    match perms.directory(&path) {
        (Access::Ask, root) => Found::Ask(Source::Dir(root)),
        (Access::No, _) => denied(&format!("reading {}", repo::tilde(&path))),
        (Access::Yes, _) => Found::Text(Clean::new(&look(&path))),
    }
}

fn resolve(raw: &str, cwd: &Path) -> PathBuf {
    let raw = raw.trim();
    match raw.strip_prefix('~') {
        Some(rest) if rest.is_empty() || rest.starts_with('/') => state::home().join(rest.trim_start_matches('/')),
        _ => cwd.join(raw),
    }
}

/// `path:start-end` or `path:start`, checking first whether the literal path exists.
fn split_read(raw: &str, request: &Request, perms: &Perms) -> (String, Option<(usize, Option<usize>)>) {
    let raw = raw.trim();
    if let Some((prefix, suffix)) = raw.rsplit_once(':')
        && !prefix.is_empty()
        && let Some(range) = panes::parse_range(suffix)
    {
        let literal = canonical(&resolve(raw, &request.cwd));
        if perms.directory(&literal).0 == Access::Yes && literal.exists() {
            return (raw.to_string(), None);
        }
        return (prefix.to_string(), Some(range));
    }
    (raw.to_string(), None)
}

/// `pattern path` when the last token is a path, else `pattern` under `.`.
fn split_grep(raw: &str, request: &Request, perms: &Perms) -> (String, String) {
    let raw = raw.trim();
    if let Some((pat, tail)) = raw.rsplit_once(char::is_whitespace) {
        let pat = pat.trim();
        let tail = tail.trim();
        if !pat.is_empty() && !tail.is_empty() {
            let looks_like_path = tail == "."
                || tail == ".."
                || tail.contains('/')
                || (perms.directory(&canonical(&request.cwd)).0 == Access::Yes
                    && resolve(tail, &request.cwd).exists());
            if looks_like_path {
                return (pat.to_string(), tail.to_string());
            }
        }
    }
    (raw.to_string(), ".".into())
}

/// `src/*.rs` looks for `*.rs` under `src`.
fn split_find(pattern: &str) -> (String, String) {
    match pattern.trim().rsplit_once('/') {
        Some((dir, name)) if !dir.contains('*') && !name.is_empty() => {
            (if dir.is_empty() { "/".into() } else { dir.to_string() }, name.to_string())
        }
        _ => (".".into(), pattern.trim().trim_start_matches("**/").to_string()),
    }
}

/// Names in a directory, directories first, with a slash after them.
pub fn list(path: &Path) -> String {
    let entries = match fs::read_dir(path) {
        Ok(entries) => entries,
        Err(e) => return format!("can't list it: {}", e.kind()),
    };
    let mut names: Vec<(bool, String)> = entries
        .flatten()
        .map(|e| {
            let dir = e.path().is_dir();
            (!dir, format!("{}{}", e.file_name().to_string_lossy(), if dir { "/" } else { "" }))
        })
        .collect();
    names.sort();
    let more = names.len().saturating_sub(ENTRIES);
    let mut out: Vec<String> = names.into_iter().take(ENTRIES).map(|(_, n)| n).collect();
    if out.is_empty() {
        out.push("(empty)".into());
    }
    if more > 0 {
        out.push(format!("... and {more} more"));
    }
    out.join("\n")
}

#[cfg(test)]
fn read(path: &Path) -> String {
    read_range(path, None)
}

pub fn read_range(path: &Path, range: Option<(usize, Option<usize>)>) -> String {
    if path.is_dir() {
        return format!("it is a directory:\n{}", list(path));
    }
    let mut bytes = Vec::new();
    let file = match fs::File::open(path) {
        // A pipe or a device could block for ever.
        Ok(f) if f.metadata().is_ok_and(|m| m.is_file()) => f,
        Ok(_) => return "not a regular file".into(),
        Err(e) => return format!("can't read it: {}", e.kind()),
    };
    let size = file.metadata().map(|m| m.len()).unwrap_or(0);
    if let Err(e) = file.take(READ_SCAN_MAX).read_to_end(&mut bytes) {
        return format!("can't read it: {}", e.kind());
    }
    if bytes[..bytes.len().min(READ_BYTES)].contains(&0) {
        return "a binary file".into();
    }
    let more_bytes = size > READ_SCAN_MAX;
    let text = String::from_utf8_lossy(&bytes);
    let lines: Vec<&str> = text.lines().collect();
    if lines.is_empty() {
        return String::new();
    }
    let total = lines.len();
    let (req_start, req_end) = range.unwrap_or((1, None));
    let start = req_start.max(1);
    if start > total {
        return format!("file has only {total} lines");
    }
    let want_end = req_end.unwrap_or(total).min(total);
    let mut out: Vec<String> = Vec::new();
    let mut out_bytes = 0usize;
    let mut raw_bytes = 0usize;
    let mut cut_line = false;
    for n in start..=want_end {
        let line = lines[n - 1];
        let formatted = format!("{n}: {line}");
        let add = formatted.len() + usize::from(!out.is_empty());
        if !out.is_empty() && out_bytes + add > READ_BYTES {
            break;
        }
        if formatted.len() > READ_BYTES {
            let mut cut = READ_BYTES;
            while !formatted.is_char_boundary(cut) {
                cut -= 1;
            }
            out.push(formatted[..cut].to_string());
            raw_bytes += READ_BYTES.min(line.len());
            cut_line = true;
            break;
        }
        out_bytes += add;
        raw_bytes += line.len() + 1;
        out.push(formatted);
    }
    let shown_end = start + out.len() - 1;
    let raw_bytes = raw_bytes.min(size as usize);
    if start > 1 || shown_end < total || cut_line || more_bytes {
        let total_str = if more_bytes { format!("{total}+") } else { total.to_string() };
        out.push(format!("... lines {start}-{shown_end} of {total_str} ({raw_bytes} of {size} bytes)"));
    }
    out.join("\n")
}

/// Files below `dir` whose name matches, `*` standing for anything.
fn find(dir: &Path, name: &str, kept_out: &[PathBuf]) -> String {
    let pattern = if name.contains('*') { name.to_lowercase() } else { format!("*{}*", name.to_lowercase()) };
    let places = |dir: &Path| repo::places(dir).into_iter().map(|(place, _)| place).collect::<Vec<_>>();
    let mut queue = std::collections::VecDeque::from([(dir.to_path_buf(), places(dir), 0)]);
    let (mut found, mut seen, mut stopped) = (Vec::new(), 0usize, None);
    while let Some((at, at_places, depth)) = queue.pop_front() {
        let mut entries: Vec<_> = fs::read_dir(&at).into_iter().flatten().flatten().collect();
        entries.sort_by_key(|e| e.file_name());
        for entry in entries {
            seen += 1;
            if seen > WALK_ENTRIES {
                stopped = Some(format!("... stopped after {WALK_ENTRIES} entries"));
                queue.clear();
                break;
            }
            let file_name = entry.file_name().to_string_lossy().into_owned();
            // Links aren't followed, so this can't leave the directory.
            let is_dir = entry.file_type().is_ok_and(|t| t.is_dir());
            if glob(&pattern, &file_name.to_lowercase()) {
                if found.len() >= FIND_RESULTS {
                    stopped = Some(format!("... stopped at {FIND_RESULTS} results"));
                    queue.clear();
                    break;
                }
                let path = entry.path();
                let shown = path.strip_prefix(dir).unwrap_or(&path).display().to_string();
                found.push(if is_dir { shown + "/" } else { shown });
            }
            let path = entry.path();
            if !is_dir || depth >= 8 || SKIP.contains(&file_name.as_str()) {
                continue;
            }
            let in_places = if !kept_out.is_empty() && repo::is_linked(&path) {
                places(&path)
            } else {
                at_places.iter().map(|place| place.join(&file_name)).collect()
            };
            if !in_places.iter().any(|place| kept_out.contains(place)) {
                queue.push_back((path, in_places, depth + 1));
            }
        }
    }
    if found.is_empty() {
        return match stopped {
            Some(note) => format!("nothing matches\n{note}"),
            None => "nothing matches".into(),
        };
    }
    if let Some(note) = stopped {
        found.push(note);
    }
    found.join("\n")
}

/// Lines in files under `root` matching `pattern` (case-insensitive, literal fallback).
fn grep(root: &Path, pattern: &str, kept_out: &[PathBuf]) -> String {
    let re = RegexBuilder::new(pattern)
        .case_insensitive(true)
        .size_limit(1 << 20)
        .build()
        .or_else(|_| RegexBuilder::new(&regex::escape(pattern)).case_insensitive(true).build())
        .expect("escaped regex is valid");
    let mut found: Vec<String> = Vec::new();
    let mut bytes = 0usize;
    let mut stopped: Option<String> = None;

    let mut search_file = |path: &Path, label: &str| -> bool {
        if is_sensitive(path) {
            return true;
        }
        let Ok(file) = fs::File::open(path) else { return true };
        let Ok(meta) = file.metadata() else { return true };
        if !meta.is_file() || meta.len() > GREP_FILE_BYTES {
            return true;
        }
        let mut buf = Vec::new();
        if file.take(GREP_FILE_BYTES).read_to_end(&mut buf).is_err() || buf.contains(&0) {
            return true;
        }
        let text = String::from_utf8_lossy(&buf);
        for (i, line) in text.lines().enumerate() {
            if !re.is_match(line) {
                continue;
            }
            if found.len() >= GREP_MATCHES {
                stopped = Some(format!("... stopped at {GREP_MATCHES} matches"));
                return false;
            }
            let clipped = match line.char_indices().nth(GREP_LINE_CHARS) {
                Some((end, _)) => format!("{}…", &line[..end]),
                None => line.to_string(),
            };
            let entry = format!("{label}:{}: {clipped}", i + 1);
            let add = entry.len() + usize::from(!found.is_empty());
            if !found.is_empty() && bytes + add > GREP_BYTES {
                stopped = Some(format!("... cut off at {GREP_BYTES} bytes"));
                return false;
            }
            bytes += add;
            found.push(entry);
        }
        true
    };

    if root.is_file() {
        let label = root.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_else(|| root.display().to_string());
        search_file(root, &label);
    } else {
        let places = |dir: &Path| repo::places(dir).into_iter().map(|(place, _)| place).collect::<Vec<_>>();
        let mut queue = std::collections::VecDeque::from([(root.to_path_buf(), places(root), 0)]);
        let mut seen = 0usize;
        'walk: while let Some((at, at_places, depth)) = queue.pop_front() {
            let mut entries: Vec<_> = fs::read_dir(&at).into_iter().flatten().flatten().collect();
            entries.sort_by_key(|e| e.file_name());
            for entry in entries {
                seen += 1;
                if seen > WALK_ENTRIES {
                    stopped = Some(format!("... stopped after {WALK_ENTRIES} entries"));
                    break 'walk;
                }
                let file_name = entry.file_name().to_string_lossy().into_owned();
                let Ok(ft) = entry.file_type() else { continue };
                let path = entry.path();
                // Links aren't followed, so this can't leave the directory.
                if ft.is_file() {
                    let label = path.strip_prefix(root).unwrap_or(&path).display().to_string();
                    if !search_file(&path, &label) {
                        break 'walk;
                    }
                    continue;
                }
                if !ft.is_dir() || depth >= 8 || SKIP.contains(&file_name.as_str()) {
                    continue;
                }
                let in_places = if !kept_out.is_empty() && repo::is_linked(&path) {
                    places(&path)
                } else {
                    at_places.iter().map(|place| place.join(&file_name)).collect()
                };
                if !in_places.iter().any(|place| kept_out.contains(place)) {
                    queue.push_back((path, in_places, depth + 1));
                }
            }
        }
    }

    if found.is_empty() {
        return match stopped {
            Some(note) => format!("nothing matches\n{note}"),
            None => "nothing matches".into(),
        };
    }
    if let Some(note) = stopped {
        found.push(note);
    }
    found.join("\n")
}

fn glob(pattern: &str, text: &str) -> bool {
    let mut parts = pattern.split('*');
    let first = parts.next().unwrap_or("");
    let Some(mut rest) = text.strip_prefix(first) else { return false };
    let mut parts: Vec<&str> = parts.collect();
    let Some(last) = parts.pop() else { return rest.is_empty() };
    for part in parts {
        match rest.find(part) {
            Some(i) => rest = &rest[i + part.len()..],
            None => return false,
        }
    }
    rest.ends_with(last)
}

fn search_history(query: &str, request: &Request, perms: &Perms) -> Found {
    match perms.check(&Source::GlobalHistory) {
        Access::Ask => Found::Ask(Source::GlobalHistory),
        access => {
            let entries = request.history(access == Access::Yes);
            let (mut found, total) = history::search_with_total(entries, query, 25);
            if !found.is_empty() {
                let more = total.saturating_sub(found.len());
                if more > 0 {
                    found.push(format!("... and {more} more matches"));
                }
                Found::Text(Clean::new(&found.join("\n")))
            } else if access == Access::No {
                denied("searching the full shell history; nothing matches in the assistant's own")
            } else {
                Found::Text(Clean::fixed("nothing matches"))
            }
        }
    }
}

/// The start of a manual page, or the parts that mention the words after its name.
fn man(request: &str) -> Clean {
    let mut words = request.split_whitespace();
    let name = words.next().unwrap_or("");
    let about: Vec<String> = words.map(str::to_lowercase).collect();
    if name.is_empty() || name.starts_with('-') || !name.chars().all(|c| c.is_ascii_alphanumeric() || "._+-".contains(c)) {
        return Clean::fixed("not a command name");
    }
    let out = Command::new("man")
        .arg(name)
        .env("MANPAGER", "cat")
        .env("PAGER", "cat")
        .env("MANWIDTH", "100")
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output();
    let text = out.map(|o| plain(&String::from_utf8_lossy(&o.stdout))).unwrap_or_default();
    if text.trim().is_empty() {
        return Clean::fixed("no manual page");
    }
    let selected = if about.is_empty() {
        text
    } else {
        let matched: Vec<&str> = text
            .split("\n\n")
            .filter(|p| {
                let p = p.to_lowercase();
                about.iter().any(|w| p.contains(w))
            })
            .collect();
        if matched.is_empty() {
            return Clean::fixed("no matching sections in manual page");
        }
        matched.join("\n\n")
    };
    let clean = Clean::new(&selected);
    let total = clean.as_str().len();
    if total > MAN_BYTES {
        let mut head = clean.head(MAN_BYTES);
        head.push(&Clean::new(&format!("\n... cut off at {MAN_BYTES} of {total} bytes")));
        head
    } else {
        clean
    }
}

/// Without the backspaces that make text bold or underlined.
fn plain(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for c in text.chars() {
        if c == '\u{8}' {
            out.pop();
        } else {
            out.push(c);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn globs() {
        assert!(glob("*.rs", "main.rs"));
        assert!(glob("*main*", "src-main.rs"));
        assert!(glob("a*b*c", "axxbyyc"));
        assert!(glob("main.rs", "main.rs"));
        assert!(!glob("*.rs", "main.rsx"));
        assert!(!glob("a*b*c", "acb"));
        assert!(!glob("main.rs", "main.rs.bak"));
    }

    #[test]
    fn find_patterns_can_name_a_directory() {
        assert_eq!(split_find("src/*.rs"), ("src".into(), "*.rs".into()));
        assert_eq!(split_find("*.rs"), (".".into(), "*.rs".into()));
        assert_eq!(split_find("**/*.rs"), (".".into(), "*.rs".into()));
        assert_eq!(split_find("/etc/hosts"), ("/etc".into(), "hosts".into()));
    }

    #[test]
    fn manual_pages_take_a_name_only() {
        for bad in ["", "-P", "a/b", "ls;id", "$(id)"] {
            assert_eq!(man(bad).as_str(), "not a command name", "{bad}");
        }
        assert_eq!(plain("b\u{8}bo\u{8}old"), "bold");
    }

    #[test]
    fn needs_read_as_the_prompt_describes_them() {
        let needs: Vec<Need> = serde_json::from_str(
            r#"[{"read": "package.json"}, {"grep": "DATABASE_URL src"}, {"grep": {"pattern": "port", "path": "docs"}}, {"pane": "%3"}, {"man": "tar exclude"}]"#,
        )
        .unwrap();
        assert_eq!(needs[0], Need::Read("package.json".into()));
        assert_eq!(needs[1], Need::Grep(Grep::Text("DATABASE_URL src".into())));
        assert_eq!(needs[2].describe(), "grep port docs");
        assert_eq!(needs[4].describe(), "man tar exclude");
    }

    #[test]
    fn read_numbers_lines_supports_ranges_and_reports_truncation() {
        let dir = std::env::temp_dir().join(format!("zcc-read-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let file = dir.join("big.txt");
        let content: String = (1..=300).map(|i| format!("line {i:03} {}\n", "x".repeat(40))).collect();
        fs::write(&file, &content).unwrap();

        let head = read(&file);
        assert!(head.starts_with("1: line 001 "));
        assert!(head.contains("... lines 1-"));
        assert!(head.contains(" of 300 ("));

        let mid = read_range(&file, Some((250, Some(252))));
        assert!(mid.starts_with("250: line 250 "));
        assert!(mid.contains("252: line 252 "));
        assert!(mid.contains("... lines 250-252 of 300 ("));

        assert_eq!(read_range(&file, Some((500, None))), "file has only 300 lines");

        let small = dir.join("small.txt");
        fs::write(&small, "one\ntwo\n").unwrap();
        assert_eq!(read(&small), "1: one\n2: two");

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn grep_finds_matches_skips_sensitive_and_binary_and_reports_caps() {
        let dir = std::env::temp_dir().join(format!("zcc-grep-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(dir.join("sub")).unwrap();
        fs::write(dir.join("a.txt"), "hello\nDATABASE_URL=postgres://db\n").unwrap();
        fs::write(dir.join(".env"), "DATABASE_URL=secret\n").unwrap();
        fs::write(dir.join("bin.dat"), b"DATABASE_URL\0binary").unwrap();
        fs::write(dir.join("sub/many.txt"), "match\n".repeat(80)).unwrap();

        let out = grep(&dir, "database_url", &[]);
        assert_eq!(out, "a.txt:2: DATABASE_URL=postgres://db");

        // Invalid regex falls back to literal search.
        fs::write(dir.join("re.txt"), "value [unclosed here\n").unwrap();
        assert_eq!(grep(&dir, "[unclosed", &[]), "re.txt:1: value [unclosed here");

        let capped = grep(&dir, "match", &[]);
        assert!(capped.contains("... stopped at 60 matches"));

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn find_reports_when_capped() {
        let dir = std::env::temp_dir().join(format!("zcc-find-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        for i in 0..65 {
            fs::write(dir.join(format!("f{i:02}.txt")), "").unwrap();
        }
        let out = find(&dir, "*.txt", &[]);
        assert!(out.contains("... stopped at 60 results"));
        let _ = fs::remove_dir_all(&dir);
    }
}
