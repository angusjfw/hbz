//! `zcc init zsh`: the shell side, with settings filled in.

use crate::{config::Config, state};

const ZSH: &str = include_str!("../shell/init.zsh");

pub fn zsh(config: &Config) -> Result<String, String> {
    let bin = std::env::current_exe().map_err(|e| e.to_string())?;
    let lines = state::lines_dir();
    state::make_private_dir(&lines).map_err(|e| format!("{}: {e}", lines.display()))?;
    let has_deep = config.models.deep != config.models.suggest;
    let deep_on_more = usize::from(config.deep_on_more && has_deep);
    let deep_bg = usize::from(config.deep_background && has_deep);
    let script = ZSH
        .replace("@TOGGLE_KEY@", &quote(&config.toggle_key))
        .replace("@DEEP_KEY@", &quote(&config.deep_key))
        .replace("@DEEP_ON_MORE@", &deep_on_more.to_string())
        .replace("@DEEP_BG@", &deep_bg.to_string())
        .replace("@GHOST_STYLE@", &quote(&config.ghost_style))
        .replace("@NOTE_STYLE@", &quote(&config.note_style))
        .replace("@DELAY_MS@", &config.delay_ms.to_string());
    // The source says zcc throughout; the name in Cargo.toml is the real one.
    let script = if state::NAME == "zcc" { script } else { script.replace("zcc", state::NAME) };
    Ok(script
        .replace("@BIN@", &quote(&bin.to_string_lossy()))
        .replace("@LINES_DIR@", &quote(&lines.to_string_lossy())))
}

pub fn quote(s: &str) -> String {
    format!("'{}'", s.replace('\'', r"'\''"))
}
