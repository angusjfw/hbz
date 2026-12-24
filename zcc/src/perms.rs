//! What may be read. The config sets a policy for each source; where that is
//! `ask`, the answers are remembered in the state directory.

use crate::{
    config::{Config, Policy},
    line::Line,
    repo, state,
};
use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeMap,
    fmt, io,
    path::{Path, PathBuf},
    str::FromStr,
};

/// Something that needs permission. Its text form travels to the shell and back.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Source {
    /// A directory and everything below it.
    Dir(PathBuf),
    OtherPanes,
    GlobalHistory,
}

impl fmt::Display for Source {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        match self {
            Source::Dir(path) => write!(f, "dir:{}", path.display()),
            Source::OtherPanes => f.write_str("other-panes"),
            Source::GlobalHistory => f.write_str("global-history"),
        }
    }
}

impl FromStr for Source {
    type Err = String;
    fn from_str(s: &str) -> Result<Self, String> {
        match s {
            "other-panes" => Ok(Source::OtherPanes),
            "global-history" => Ok(Source::GlobalHistory),
            _ => match s.strip_prefix("dir:").map(PathBuf::from) {
                Some(p) if p.is_absolute() => Ok(Source::Dir(p)),
                _ => Err(format!("`{s}` is not a permission")),
            },
        }
    }
}

impl Source {
    pub fn question(&self) -> String {
        match self {
            Source::Dir(path) => format!("read files in {}?", visible(&repo::tilde(path))),
            Source::OtherPanes => "read your other tmux panes?".into(),
            Source::GlobalHistory => "search all of your shell history?".into(),
        }
    }
}

/// `text` with anything that isn't plain to see spelt out, so a directory's name
/// can't change how the question reads.
fn visible(text: &str) -> String {
    let hidden = |c: char| {
        c.is_control()
            || matches!(c, '\u{ad}' | '\u{61c}' | '\u{180e}' | '\u{200b}'..='\u{200f}' | '\u{2028}'..='\u{202e}')
            || matches!(c, '\u{2060}'..='\u{206f}' | '\u{feff}' | '\u{e0000}'..='\u{e007f}')
    };
    text.chars().map(|c| if hidden(c) { c.escape_default().to_string() } else { c.to_string() }).collect()
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Access {
    Yes,
    No,
    /// Not settled yet.
    Ask,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize, clap::ValueEnum)]
#[serde(rename_all = "lowercase")]
pub enum Answer {
    Once,
    Always,
    Never,
}

#[derive(Serialize, Deserialize, Default, Debug)]
#[serde(transparent)]
pub struct Remembered(pub BTreeMap<String, Answer>);

fn file() -> PathBuf {
    state::dir().join("permissions.json")
}

impl Remembered {
    pub fn load() -> Self {
        state::read_json(&file())
    }

    pub fn change(edit: impl FnOnce(&mut Self)) -> io::Result<()> {
        let _lock = state::lock()?;
        let mut all = Self::load();
        edit(&mut all);
        state::write_json(&file(), &all)
    }

    fn get(&self, source: &Source) -> Option<Answer> {
        self.0.get(&source.to_string()).copied()
    }
}

/// Everything needed to decide, read once for each request.
pub struct Perms<'a> {
    config: &'a Config,
    remembered: Remembered,
    once: Vec<Source>,
}

impl<'a> Perms<'a> {
    pub fn new(config: &'a Config, line: &Line) -> Self {
        let once = line.once.iter().filter_map(|s| s.parse().ok()).collect();
        Perms { config, remembered: Remembered::load(), once }
    }

    pub fn check(&self, source: &Source) -> Access {
        match source {
            Source::Dir(path) => self.directory(path).0,
            _ => {
                let policy = match source {
                    Source::OtherPanes => self.config.context.other_panes,
                    _ => self.config.context.global_history,
                };
                if self.once.contains(source) && policy == Policy::Ask {
                    return Access::Yes;
                }
                settle(policy, self.remembered.get(source))
            }
        }
    }

    /// Whether `path` may be read, and the directory to ask about if that isn't
    /// settled. The nearest answer above a path decides, so one directory can be
    /// kept out of an approved one. In a worktree the answer for the same place in
    /// the main copy counts too, and any of them can say never.
    pub fn directory(&self, path: &Path) -> (Access, PathBuf) {
        let dir = if path.is_dir() { path } else { path.parent().unwrap_or(path) };
        let root = repo::root(dir);
        if self.config.context.directories != Policy::Ask {
            return (settle(self.config.context.directories, None), root);
        }
        let nearest = |from: &Path| {
            from.ancestors().find_map(|a| {
                let source = Source::Dir(a.to_path_buf());
                match self.remembered.get(&source) {
                    Some(answer) => Some(answer),
                    None => self.once.contains(&source).then_some(Answer::Once),
                }
            })
        };
        let answers: Vec<Answer> = repo::places(path)
            .iter()
            .filter_map(|(place, sure)| nearest(place).filter(|answer| *sure || *answer == Answer::Never))
            .collect();
        let access = match answers.as_slice() {
            [] => Access::Ask,
            all if all.contains(&Answer::Never) => Access::No,
            _ => Access::Yes,
        };
        (access, root)
    }

    /// Directories the user has said never to read.
    pub fn kept_out(&self) -> Vec<PathBuf> {
        if self.config.context.directories != Policy::Ask {
            return Vec::new();
        }
        let never = self.remembered.0.iter().filter(|(_, answer)| **answer == Answer::Never);
        never.filter_map(|(what, _)| what.strip_prefix("dir:").map(PathBuf::from)).collect()
    }

    /// What to ask about when the assistant is turned on in `cwd`.
    pub fn open_questions(&self, cwd: &Path, in_tmux: bool) -> Vec<Source> {
        let mut open = Vec::new();
        if let (Access::Ask, root) = self.directory(&canonical(cwd)) {
            open.push(Source::Dir(root));
        }
        if in_tmux && self.check(&Source::OtherPanes) == Access::Ask {
            open.push(Source::OtherPanes);
        }
        if self.check(&Source::GlobalHistory) == Access::Ask {
            open.push(Source::GlobalHistory);
        }
        open
    }
}

fn settle(policy: Policy, answer: Option<Answer>) -> Access {
    match (policy, answer) {
        (Policy::Allow, _) | (Policy::Ask, Some(Answer::Always | Answer::Once)) => Access::Yes,
        (Policy::Deny, _) | (Policy::Ask, Some(Answer::Never)) => Access::No,
        (Policy::Ask, None) => Access::Ask,
    }
}

pub fn canonical(path: &Path) -> PathBuf {
    path.canonicalize().unwrap_or_else(|_| path.to_path_buf())
}

/// Files that hold keys or credentials are never read or passed on, wherever
/// they are and whatever was approved.
pub fn is_sensitive(path: &Path) -> bool {
    const DIRS: [&str; 8] =
        [".ssh", ".gnupg", ".aws", ".kube", ".docker", "gcloud", ".password-store", "Keychains"];
    const NAMES: [&str; 11] = [
        ".netrc", ".npmrc", ".pypirc", ".pgpass", ".htpasswd", ".git-credentials", "kubeconfig",
        ".vault-token", ".my.cnf", "authorized_keys", ".dockercfg",
    ];
    const ENDS: [&str; 10] =
        [".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".tfstate", ".kdbx", ".ppk", ".asc"];
    const STARTS: [&str; 6] = [".env", "id_rsa", "id_ed25519", "id_ecdsa", "credentials", "secrets"];
    let parts: Vec<String> =
        path.components().map(|c| c.as_os_str().to_string_lossy().to_lowercase()).collect();
    let name = parts.last().map(String::as_str).unwrap_or("");
    parts.iter().any(|p| DIRS.iter().any(|d| d.eq_ignore_ascii_case(p)))
        || NAMES.contains(&name)
        || ENDS.iter().any(|e| name.ends_with(e))
        || STARTS.iter().any(|s| {
            // `secrets.yaml` and `credentials`, but not `secretsanta.py`.
            name.strip_prefix(s).is_some_and(|rest| *s == ".env" || !rest.starts_with(|c: char| c.is_alphanumeric()))
        })
        || name.contains(".tfstate")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn perms<'a>(config: &'a Config, answers: &[(&str, Answer)], once: &[&str]) -> Perms<'a> {
        Perms {
            config,
            remembered: Remembered(answers.iter().map(|(s, a)| (s.to_string(), *a)).collect()),
            once: once.iter().map(|s| s.parse().unwrap()).collect(),
        }
    }

    #[test]
    fn nothing_is_allowed_until_answered() {
        let config = Config::default();
        let p = perms(&config, &[], &[]);
        assert_eq!(p.check(&Source::OtherPanes), Access::Ask);
        assert_eq!(p.check(&Source::GlobalHistory), Access::Ask);
        assert_eq!(p.directory(Path::new("/nonexistent/x")).0, Access::Ask);
    }

    #[test]
    fn an_answer_covers_everything_below_and_the_nearest_wins() {
        let config = Config::default();
        let p = perms(&config, &[("dir:/a", Answer::Always), ("dir:/a/b", Answer::Never)], &["dir:/c"]);
        assert_eq!(p.directory(Path::new("/a/x/y")).0, Access::Yes);
        assert_eq!(p.directory(Path::new("/a/b/y")).0, Access::No);
        assert_eq!(p.directory(Path::new("/c/d")).0, Access::Yes);
        assert_eq!(p.directory(Path::new("/ab")).0, Access::Ask);
        assert_eq!(p.directory(Path::new("/")).0, Access::Ask);
    }

    #[test]
    fn policy_comes_before_answers() {
        let mut config = Config::default();
        config.context.other_panes = Policy::Deny;
        config.context.directories = Policy::Allow;
        let p = perms(&config, &[("other-panes", Answer::Always), ("dir:/a", Answer::Never)], &["other-panes"]);
        assert_eq!(p.check(&Source::OtherPanes), Access::No);
        assert_eq!(p.directory(Path::new("/a")).0, Access::Yes);
    }

    #[test]
    fn text_form_round_trips() {
        for s in ["dir:/a b/c", "other-panes", "global-history"] {
            assert_eq!(s.parse::<Source>().unwrap().to_string(), s);
        }
        assert!("dir:relative".parse::<Source>().is_err());
        assert!("everything".parse::<Source>().is_err());
    }

    #[test]
    fn key_files_are_never_readable() {
        for p in [
            "/p/.env", "/p/.env.local", "/p/.envrc", "/h/.ssh/config", "/h/.aws/credentials", "/p/server.pem",
            "/p/deploy.KEY", "/h/.netrc", "/p/secrets.yaml", "/p/id_rsa", "/p/id_rsa.pub", "/p/terraform.tfstate.backup",
            "/h/.config/gcloud/x.json", "/p/credentials.json",
        ] {
            assert!(is_sensitive(Path::new(p)), "{p}");
        }
        for p in ["/p/package.json", "/p/src/keyboard.rs", "/p/secretsanta.py", "/p/environment.yml", "/p/monkey.txt"] {
            assert!(!is_sensitive(Path::new(p)), "{p}");
        }
    }
}
