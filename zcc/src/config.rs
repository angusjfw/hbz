//! Settings, from `~/.config/zcc/config.toml`. Everything has a default, so the
//! file is optional. It names the variables that hold keys, never a key.

use serde::Deserialize;
use std::{collections::BTreeMap, path::PathBuf};

#[derive(Deserialize, Debug, Clone)]
#[serde(default, deny_unknown_fields)]
pub struct Config {
    /// In bindkey notation.
    pub toggle_key: String,
    /// Toggles deep mode (uses `models.deep`). Empty disables the binding.
    pub deep_key: String,
    /// Use `models.deep` when pressing Up past the last suggestion.
    pub deep_on_more: bool,
    /// Run `models.deep` in the background after fast suggestions and append new ones.
    pub deep_background: bool,
    /// How long a pause in typing counts as asking.
    pub delay_ms: u64,
    /// zsh highlight specs.
    pub ghost_style: String,
    pub note_style: String,
    /// Suggestions asked for at once; Up goes through them.
    pub suggestions: usize,
    pub timeout_ms: u64,
    pub models: Models,
    pub providers: BTreeMap<String, Provider>,
    pub context: Context,
    pub record: Record,
}

/// `provider/model` for each job.
#[derive(Deserialize, Debug, Clone)]
#[serde(default, deny_unknown_fields)]
pub struct Models {
    pub suggest: String,
    /// Answers once something has been looked up.
    pub lookup: String,
    /// Used in deep mode, on `more` when `deep_on_more` is on, and for background refine.
    pub deep: String,
    /// Writes notes, in the background.
    pub notes: String,
}

#[derive(Deserialize, Debug, Clone)]
#[serde(tag = "kind", rename_all = "lowercase", deny_unknown_fields)]
pub enum Provider {
    /// The `claude` program, with its own login.
    Claude {
        #[serde(default = "claude_program")]
        program: String,
        #[serde(default = "low")]
        effort: String,
    },
    Anthropic {
        #[serde(default = "anthropic_url")]
        url: String,
        #[serde(default = "anthropic_key")]
        key_env: String,
        #[serde(default = "low")]
        effort: String,
    },
    Ollama {
        #[serde(default = "ollama_url")]
        url: String,
        #[serde(default)]
        key_env: Option<String>,
        #[serde(default)]
        think: bool,
    },
    /// Any OpenAI-compatible chat completions API.
    OpenAi {
        #[serde(default = "openai_url")]
        url: String,
        #[serde(default)]
        key_env: Option<String>,
        #[serde(default)]
        reasoning_effort: Option<String>,
    },
    /// Any program that reads the prompt on stdin and prints a reply.
    Command { argv: Vec<String> },
}

fn claude_program() -> String {
    "claude".into()
}
fn low() -> String {
    "low".into()
}
fn anthropic_url() -> String {
    "https://api.anthropic.com".into()
}
fn anthropic_key() -> String {
    "ANTHROPIC_API_KEY".into()
}
fn ollama_url() -> String {
    "http://127.0.0.1:11434".into()
}
fn openai_url() -> String {
    "https://api.openai.com/v1".into()
}
fn openai_key() -> String {
    "OPENAI_API_KEY".into()
}

#[derive(Deserialize, Debug, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Policy {
    Ask,
    Allow,
    Deny,
}

/// What a request may draw on. `ask` settles each on first use.
#[derive(Deserialize, Debug, Clone)]
#[serde(default, deny_unknown_fields)]
pub struct Context {
    pub directories: Policy,
    pub other_panes: Policy,
    pub global_history: Policy,
    pub own_history: bool,
    pub current_pane: bool,
    pub git: bool,
    pub notes: bool,
    /// Let the model look things up before it answers.
    pub lookups: bool,
}

#[derive(Deserialize, Debug, Clone)]
#[serde(default, deny_unknown_fields)]
pub struct Record {
    pub history: bool,
    pub notes: bool,
    pub log: bool,
    /// Totals only, so it isn't affected by `zcc recording off`.
    pub cost: bool,
}

impl Default for Config {
    fn default() -> Self {
        Config {
            toggle_key: "^G".into(),
            deep_key: "^B".into(),
            deep_on_more: true,
            deep_background: false,
            delay_ms: 400,
            ghost_style: "fg=8".into(),
            note_style: "fg=6".into(),
            suggestions: 3,
            timeout_ms: 15_000,
            models: Models::default(),
            providers: BTreeMap::new(),
            context: Context::default(),
            record: Record::default(),
        }
    }
}

impl Default for Models {
    fn default() -> Self {
        let haiku = "claude/claude-haiku-5-5".to_string();
        Models { suggest: haiku.clone(), lookup: haiku.clone(), deep: haiku.clone(), notes: haiku }
    }
}

impl Default for Context {
    fn default() -> Self {
        Context {
            directories: Policy::Ask,
            other_panes: Policy::Ask,
            global_history: Policy::Ask,
            own_history: true,
            current_pane: true,
            git: true,
            notes: true,
            lookups: true,
        }
    }
}

impl Default for Record {
    fn default() -> Self {
        Record { history: true, notes: true, log: true, cost: true }
    }
}

pub fn path() -> PathBuf {
    crate::state::xdg("XDG_CONFIG_HOME", ".config").join("config.toml")
}

impl Config {
    pub fn load() -> Result<Config, String> {
        let path = path();
        match std::fs::read_to_string(&path) {
            Ok(text) => {
                toml::from_str(&text).map_err(|e| format!("{}: {}", path.display(), e.message()))
            }
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Config::default()),
            Err(e) => Err(format!("{}: {e}", path.display())),
        }
    }

    /// The provider name, configuration and model behind `provider/model`.
    /// Built-in providers need no entry in the file.
    pub fn resolve(&self, spec: &str) -> Result<(String, Provider, String), String> {
        let (name, model) = spec
            .split_once('/')
            .ok_or_else(|| format!("model `{spec}` should be `provider/model`"))?;
        let provider = match (self.providers.get(name), name) {
            (Some(p), _) => p.clone(),
            (None, "claude") => Provider::Claude { program: claude_program(), effort: low() },
            (None, "anthropic") => {
                Provider::Anthropic { url: anthropic_url(), key_env: anthropic_key(), effort: low() }
            }
            (None, "ollama") => Provider::Ollama { url: ollama_url(), key_env: None, think: false },
            (None, "openai") => {
                Provider::OpenAi { url: openai_url(), key_env: Some(openai_key()), reasoning_effort: None }
            }
            _ => return Err(format!("no provider `{name}` in the config")),
        };
        Ok((name.to_string(), provider, model.to_string()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_readme_shows_the_defaults() {
        let readme = include_str!("../README.md");
        let blocks: Vec<&str> = readme.split("```toml\n").skip(1).filter_map(|b| b.split("```").next()).collect();
        let [models, providers, settings] = blocks[..] else { panic!("three blocks of settings") };
        let default = format!("{:?}", Config::default());
        for block in [models, settings] {
            assert_eq!(format!("{:?}", toml::from_str::<Config>(block).unwrap()), default);
        }
        for line in settings.lines().filter(|l| l.contains(" = ")) {
            let key = line.split(" = ").next().unwrap();
            assert!(default.contains(&format!("{key}: ")), "{key}");
        }
        assert_eq!(toml::from_str::<Config>(providers).unwrap().providers.len(), 3);
    }
}
