//! Things the model can ask to see before it answers. All of them only read, and
//! each checks permission itself.

use crate::{
    clean::Clean,
    context::Request,
    history, panes,
    perms::{Access, Perms, Source, canonical, is_sensitive},
    repo, state,
};
use serde::{Deserialize, Serialize};
use std::{
    fs,
    io::Read,
    path::{Path, PathBuf},
    process::{Command, Stdio},
};

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
#[serde(rename_all = "lowercase")]
pub enum Need {
    List(String),
    Find(String),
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
const MAN_BYTES: usize = 6_000;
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
            Need::Read(p) => format!("read {p}"),
            Need::History(q) => format!("history {q}"),
            Need::Pane(id) => format!("pane {id}"),
            Need::Man(name) => format!("man {name}"),
        }
    }

    pub fn look(&self, request: &Request, perms: &Perms) -> Found {
        match self {
            Need::List(p) => in_directory(p, request, perms, list),
            Need::Read(p) => in_directory(p, request, perms, read),
            Need::Find(p) => {
                let (dir, name) = split_find(p);
                in_directory(&dir, request, perms, |path| find(path, &name, &perms.kept_out()))
            }
            Need::History(query) => search_history(query, request, perms),
            Need::Pane(id) => match perms.check(&Source::OtherPanes) {
                Access::Ask => Found::Ask(Source::OtherPanes),
                Access::No => denied("reading other tmux panes"),
                Access::Yes => Found::Text(
                    panes::text(id, 200, &request.hidden)
                        .map(|t| t.tail(12_000))
                        .unwrap_or_else(|| Clean::fixed("no such pane")),
                ),
            },
            Need::Man(name) => Found::Text(man(name)),
        }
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

pub fn read(path: &Path) -> String {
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
    if let Err(e) = file.take(READ_BYTES as u64).read_to_end(&mut bytes) {
        return format!("can't read it: {}", e.kind());
    }
    if bytes.contains(&0) {
        return "a binary file".into();
    }
    let mut text = String::from_utf8_lossy(&bytes).into_owned();
    if size as usize > READ_BYTES {
        text.push_str(&format!("\n... cut off at {READ_BYTES} of {size} bytes"));
    }
    text
}

/// Files below `dir` whose name matches, `*` standing for anything.
fn find(dir: &Path, name: &str, kept_out: &[PathBuf]) -> String {
    let pattern = if name.contains('*') { name.to_lowercase() } else { format!("*{}*", name.to_lowercase()) };
    let places = |dir: &Path| repo::places(dir).into_iter().map(|(place, _)| place).collect::<Vec<_>>();
    let mut queue = std::collections::VecDeque::from([(dir.to_path_buf(), places(dir), 0)]);
    let (mut found, mut seen) = (Vec::new(), 0);
    while let Some((at, at_places, depth)) = queue.pop_front() {
        let mut entries: Vec<_> = fs::read_dir(&at).into_iter().flatten().flatten().collect();
        entries.sort_by_key(|e| e.file_name());
        for entry in entries {
            seen += 1;
            if seen > 20_000 || found.len() >= 60 {
                queue.clear();
                break;
            }
            let file_name = entry.file_name().to_string_lossy().into_owned();
            // Links aren't followed, so this can't leave the directory.
            let is_dir = entry.file_type().is_ok_and(|t| t.is_dir());
            if glob(&pattern, &file_name.to_lowercase()) {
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
    if found.is_empty() { "nothing matches".into() } else { found.join("\n") }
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
            let found = history::search(entries, query, 25);
            if !found.is_empty() {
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
    if about.is_empty() {
        return Clean::new(&text).head(MAN_BYTES);
    }
    let paragraphs = text.split("\n\n").filter(|p| {
        let p = p.to_lowercase();
        about.iter().any(|w| p.contains(w))
    });
    Clean::new(&paragraphs.collect::<Vec<_>>().join("\n\n")).head(MAN_BYTES)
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
        let needs: Vec<Need> =
            serde_json::from_str(r#"[{"read": "package.json"}, {"pane": "%3"}, {"man": "tar exclude"}]"#).unwrap();
        assert_eq!(needs[0], Need::Read("package.json".into()));
        assert_eq!(needs[2].describe(), "man tar exclude");
    }
}
