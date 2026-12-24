//! The one place secrets are taken out of text.
//!
//! Prompts, history, notes and the log only accept [`Clean`], and the only ways
//! to make one go through here, so nothing can be sent or stored without it.

use regex::Regex;
use serde::{Deserialize, Serialize};
use std::{ops::Range, sync::OnceLock};

pub const REDACTED: &str = "<redacted>";

/// Text with secrets and control characters removed.
#[derive(Clone, Debug, Default, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(from = "String", into = "String")]
pub struct Clean(String);

impl From<String> for Clean {
    fn from(s: String) -> Self {
        Clean::new(&s)
    }
}

impl From<Clean> for String {
    fn from(c: Clean) -> Self {
        c.0
    }
}

impl std::fmt::Display for Clean {
    fn fmt(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

impl Clean {
    pub fn new(text: &str) -> Clean {
        let text = printable(text);
        Clean(replace(&text, |_| REDACTED.to_string()))
    }

    /// The program's own words, which hold no secrets.
    pub fn fixed(text: &'static str) -> Clean {
        Clean(text.to_string())
    }

    /// The line being typed. Each secret becomes a numbered placeholder, so the
    /// model can still say where it goes; `restore` puts it back.
    pub fn line(text: &str) -> (Clean, Secrets) {
        let text = printable(text);
        let mut found: Vec<String> = Vec::new();
        let clean = replace(&text, |secret| {
            let at = found.iter().position(|s| s == secret).unwrap_or_else(|| {
                found.push(secret.to_string());
                found.len() - 1
            });
            format!("<secret-{}>", at + 1)
        });
        (Clean(clean), Secrets(found))
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }

    pub fn is_empty(&self) -> bool {
        self.0.trim().is_empty()
    }

    pub fn push(&mut self, more: &Clean) {
        self.0.push_str(&more.0);
    }

    pub fn push_fixed(&mut self, more: &'static str) {
        self.0.push_str(more);
    }

    /// The first `max` bytes or so, on a character boundary.
    pub fn head(&self, max: usize) -> Clean {
        let mut end = max.min(self.0.len());
        while !self.0.is_char_boundary(end) {
            end -= 1;
        }
        Clean(self.0[..end].to_string())
    }

    /// The last `max` bytes or so, from the start of a line.
    pub fn tail(&self, max: usize) -> Clean {
        if self.0.len() <= max {
            return self.clone();
        }
        let mut start = self.0.len() - max;
        while !self.0.is_char_boundary(start) {
            start += 1;
        }
        let start = self.0[start..].find('\n').map_or(start, |n| start + n + 1);
        Clean(self.0[start..].to_string())
    }
}

/// Secrets taken out of the line, kept in memory only.
#[derive(Default)]
pub struct Secrets(Vec<String>);

impl Secrets {
    pub fn restore(&self, command: &str) -> String {
        self.0.iter().enumerate().fold(command.to_string(), |text, (i, secret)| {
            text.replace(&format!("<secret-{}>", i + 1), secret)
        })
    }
}

fn replace(text: &str, mut with: impl FnMut(&str) -> String) -> String {
    let mut out = String::with_capacity(text.len());
    let mut at = 0;
    for span in spans(text) {
        out.push_str(&text[at..span.start]);
        out.push_str(&with(&text[span.clone()]));
        at = span.end;
    }
    out.push_str(&text[at..]);
    out
}

/// Without control characters, or the invisible ones that can make text read
/// differently from what it is.
pub fn printable(text: &str) -> String {
    text.chars().filter(|&c| c == '\n' || c == '\t' || !(c.is_control() || invisible(c))).collect()
}

pub fn invisible(c: char) -> bool {
    matches!(c, '\u{200b}'..='\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2060}'..='\u{206f}'
        | '\u{feff}' | '\u{00ad}' | '\u{061c}' | '\u{e0000}'..='\u{e007f}')
}

/// Where the secrets are: in order, not overlapping.
fn spans(text: &str) -> Vec<Range<usize>> {
    let mut all: Vec<Range<usize>> = Vec::new();
    for secret in env_secrets() {
        all.extend(text.match_indices(secret.as_str()).map(|(i, s)| i..i + s.len()));
    }
    for pattern in patterns() {
        for found in pattern.captures_iter(text) {
            // The secret is the group named for it, or else the whole match.
            let m = found.name("s").or_else(|| found.get(0)).expect("a match has group 0");
            let trimmed = m.as_str().trim_matches(['"', '\'']);
            if trimmed.is_empty() || is_reference(trimmed) {
                continue;
            }
            let start = m.start() + m.as_str().find(trimmed).unwrap_or(0);
            all.push(start..start + trimmed.len());
        }
    }
    for m in long_token().find_iter(text) {
        if looks_random(m.as_str()) {
            all.push(m.range());
        }
    }
    all.sort_by_key(|r| (r.start, r.end));
    let mut merged: Vec<Range<usize>> = Vec::new();
    for r in all {
        match merged.last_mut() {
            Some(last) if r.start < last.end => last.end = last.end.max(r.end),
            _ => merged.push(r),
        }
    }
    merged
}

/// `$TOKEN` and `$(pass show x)` say where a secret is, not what it is.
fn is_reference(value: &str) -> bool {
    value.starts_with(['$', '`', '<']) || value.starts_with("op://")
}

fn long_token() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"[A-Za-z0-9_+=-]{36,}").expect("a valid pattern"))
}

/// Mixed case and digits throughout. A commit hash or a long file name isn't.
fn looks_random(token: &str) -> bool {
    let count = |f: fn(char) -> bool| token.chars().filter(|&c| f(c)).count();
    count(|c| c.is_ascii_uppercase()) >= 4
        && count(|c| c.is_ascii_lowercase()) >= 4
        && count(|c| c.is_ascii_digit()) >= 4
}

fn patterns() -> &'static [Regex] {
    static RE: OnceLock<Vec<Regex>> = OnceLock::new();
    RE.get_or_init(|| {
        // Names that hold secrets, in assignments, headers, JSON and flags.
        let name = r"(?:pass(?:word|wd|phrase)?|pwd|secret|token|credentials?|api[_-]?key|access[_-]?key|secret[_-]?key|private[_-]?key|auth[_-]?key|encryption[_-]?key|signing[_-]?key)";
        let value = r#""[^"\n]*"|'[^'\n]*'|[^\s;&|"']+"#;
        [
            r"(?s)-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\z)".to_string(),
            // Tokens with a known shape.
            r"\bsk-[A-Za-z0-9_-]{16,}".into(),
            r"\bgh[pousr]_[A-Za-z0-9]{20,}".into(),
            r"\bgithub_pat_[A-Za-z0-9_]{20,}".into(),
            r"\bglpat-[A-Za-z0-9_-]{16,}".into(),
            r"\bxox[abeoprs]-[A-Za-z0-9-]{10,}".into(),
            r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b".into(),
            r"\bAIza[A-Za-z0-9_-]{30,}".into(),
            r"\b(?:npm|hf|dop_v1|lin_api|rk_live|sk_live|sk_test|whsec|shpat)_[A-Za-z0-9]{16,}".into(),
            r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]*)?".into(),
            // user:password in a URL.
            r"[A-Za-z][A-Za-z0-9+.-]*://[^\s:/@]*:(?P<s>[^\s/@]+)@".into(),
            r"(?i)\bauthorization\b\W{1,4}(?:bearer|basic|token|digest)?\s*(?P<s>[^\s'\x22]+)".into(),
            r"(?i)\bbearer\s+(?P<s>[A-Za-z0-9._~+/=-]{8,})".into(),
            // NAME=value, "name": "value", name: value.
            format!(r#"(?i)[A-Z0-9_.-]*{name}[A-Z0-9]*["']?\s*[=:]\s*(?P<s>{value})"#),
            format!(r#"(?i)[A-Z0-9_]*(?:_KEY|_PW|_PASS)["']?=(?P<s>{value})"#),
            // --password value, -token value.
            format!(r"(?i)(?:^|\s)--?[a-z0-9-]*{name}\s+(?P<s>{value})"),
            format!(r"(?:^|\s)(?:-u|--user|--proxy-user)[\s=]*[^\s:]+:(?P<s>{value})"),
            format!(r"\b(?:mysql|mysqldump|mysqladmin|mariadb)\b[^\n|;&]*?\s-p(?P<s>{value})"),
            format!(r"\bsshpass\s+-p\s*(?P<s>{value})"),
            format!(r"\bredis-cli\b[^\n|;&]*?\s-a\s+(?P<s>{value})"),
        ]
        .iter()
        .map(|p| Regex::new(p).expect("a valid pattern"))
        .collect()
    })
}

/// Values of variables that look like they hold a secret. Shells export these,
/// so the exact text can turn up anywhere.
fn env_secrets() -> &'static [String] {
    static VALUES: OnceLock<Vec<String>> = OnceLock::new();
    VALUES.get_or_init(|| {
        let name = Regex::new(r"(?i)(KEY|TOKEN|SECRET|PASS|PWD|CREDENTIAL|AUTH|COOKIE|DSN)").expect("a valid pattern");
        let mut values: Vec<String> = std::env::vars_os()
            .filter_map(|(k, v)| Some((k.into_string().ok()?, v.into_string().ok()?)))
            .filter(|(k, v)| name.is_match(k) && v.len() >= 8 && !v.starts_with(['/', '~', '.']))
            .map(|(_, v)| v)
            .collect();
        // Longest first, so one that contains another goes whole.
        values.sort_by_key(|v| std::cmp::Reverse(v.len()));
        values
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn gone(text: &str, secret: &str) {
        let clean = Clean::new(text);
        assert!(!clean.as_str().contains(secret), "{text} -> {clean}");
        assert!(clean.as_str().contains(REDACTED), "{text} -> {clean}");
    }

    #[test]
    fn secrets_go() {
        gone("export API_TOKEN=hunter2hunter2", "hunter2");
        gone("PGPASSWORD='let me in' psql -h db", "let me in");
        gone("mysql -u root -phunter2 shop", "hunter2");
        gone("curl -u bob:hunter2 https://x.test", "hunter2");
        gone("curl -H 'Authorization: Bearer abc.def.ghi' x.test", "abc.def.ghi");
        gone("curl -H \"X-Api-Key: 12345abcde\" x.test", "12345abcde");
        gone("psql postgres://bob:hunter2@db.test/shop", "hunter2");
        gone("tool --password hunter2 --verbose", "hunter2");
        gone("tool --api-key=hunter2", "hunter2");
        gone("sshpass -p hunter2 ssh box", "hunter2");
        gone("{\"client_secret\": \"hunter2\"}", "hunter2");
        gone("password: hunter2", "hunter2");
        gone("-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----", "abc");
        gone("-----BEGIN PRIVATE KEY-----\ncut off", "cut off");
        for token in ["ghp_", "github_pat_", "sk-", "glpat-", "xoxb-", "npm_"] {
            let token = format!("{token}{}", "a1B2".repeat(9));
            gone(&format!("echo {token} | pbcopy"), &token);
        }
        gone(&format!("aws configure set x AKIA{}", "ABCD1234EFGH5678"), "ABCD1234");
        gone(&format!("echo {}", "aB3".repeat(14)), "aB3aB3");
    }

    #[test]
    fn ordinary_commands_stay() {
        for text in [
            "git log --oneline -20",
            "git checkout 3f786850e387550fdab836ed7e6dc881de23001b",
            "docker run -p 8080:80 -u 1000:1000x nginx",
            "tool --token $TOKEN --verbose",
            "curl -H \"Authorization: Bearer $(pass show api)\" x.test",
            "export TOKEN=$OTHER",
            "ls ~/src/some-very-long-directory-name-with-many-words-in-it",
            "cat AVeryLongFileNameWithCapitalsButNoDigitsWhatever.txt",
            "mkdir -p src/pages",
            "brew install pass",
            "ssh -p 2222 box",
        ] {
            assert_eq!(Clean::new(text).as_str(), text.replace("1000:1000x", "1000:<redacted>"));
        }
    }

    #[test]
    fn the_typed_line_gets_its_secret_back() {
        let (clean, secrets) = Clean::line("curl -u bob:hunter2 x.test and again bob:hunter2");
        assert!(!clean.as_str().contains("bob:hunter2 x"));
        assert!(clean.as_str().starts_with("curl -u bob:<secret-1> x.test"));
        assert_eq!(secrets.restore("curl -fsS -u bob:<secret-1> x.test"), "curl -fsS -u bob:hunter2 x.test");
    }

    #[test]
    fn reading_back_cleans_again() {
        let c: Clean = serde_json::from_str("\"password=hunter2\"").unwrap();
        assert_eq!(c.as_str(), "password=<redacted>");
        let again: Clean = serde_json::from_str(&serde_json::to_string(&c).unwrap()).unwrap();
        assert_eq!(again, c);
    }

    #[test]
    fn invisible_and_control_characters_go() {
        assert_eq!(Clean::new("a\u{1b}[31mb\u{202e}c\u{200b}d\r\ne").as_str(), "a[31mbcd\ne");
    }

    #[test]
    fn cutting_keeps_whole_characters() {
        let c = Clean::new("héllo\nwörld");
        assert_eq!(c.head(2).as_str(), "h");
        assert_eq!(c.tail(8).as_str(), "wörld");
    }
}
