mod clean;
mod config;
mod context;
mod cost;
mod finish;
mod history;
mod init;
mod line;
mod lookup;
mod manage;
mod models;
mod notes;
mod panes;
mod perms;
mod prompt;
mod repo;
mod state;
mod suggest;

use clap::{Parser, Subcommand};
use std::path::PathBuf;

#[derive(Parser)]
#[command(name = state::NAME, version, about)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Print the shell setup, for ~/.zshrc
    Init { shell: Shell },
    /// List, add, change or remove notes
    Notes {
        #[command(subcommand)]
        action: Option<manage::Notes>,
    },
    /// Show or change what may be read
    Permissions {
        #[command(subcommand)]
        action: Option<manage::Permissions>,
    },
    /// Show whether lines are recorded here, or turn it on or off
    Recording {
        switch: Option<manage::Switch>,
        /// This shell only, rather than this directory
        #[arg(long)]
        session: bool,
    },
    /// Show or clear the assistant's own history
    History {
        #[command(subcommand)]
        action: Option<manage::History>,
    },
    /// Show recent lines: what was asked, suggested and run
    Log {
        /// How many lines
        #[arg(short, default_value_t = 10)]
        n: usize,
        /// Everything recorded, as JSON
        #[arg(long)]
        json: bool,
    },
    /// Show what the models have used: requests, tokens and cost
    Cost {
        /// Every day and model, as JSON
        #[arg(long)]
        json: bool,
    },

    // Used by the shell.
    #[command(hide = true)]
    Begin {
        #[arg(long)]
        line: String,
        #[arg(long)]
        cwd: PathBuf,
        #[arg(long, default_value = "")]
        pane: String,
    },
    #[command(hide = true)]
    Suggest,
    #[command(hide = true)]
    Answer {
        #[arg(long)]
        line: String,
        what: perms::Source,
        answer: perms::Answer,
    },
    #[command(hide = true)]
    Finish,
}

#[derive(Clone, clap::ValueEnum)]
enum Shell {
    Zsh,
}

fn main() {
    let result = match Cli::parse().command {
        Command::Init { shell: Shell::Zsh } => {
            config::Config::load().and_then(|c| init::zsh(&c)).map(|s| print!("{s}"))
        }
        Command::Notes { action } => manage::notes(action),
        Command::Permissions { action } => manage::permissions(action),
        Command::Recording { switch, session } => manage::recording(switch, session),
        Command::History { action } => manage::history(action),
        Command::Log { n, json } => manage::log(n, json),
        Command::Cost { json } => cost::show(json),
        Command::Begin { line, cwd, pane } => begin(&line, &cwd, &pane),
        Command::Suggest => {
            suggest::run();
            Ok(())
        }
        Command::Answer { line, what, answer } => remember(&line, &what, answer),
        Command::Finish => finish::run(),
    };
    if let Err(message) = result {
        eprintln!("{}: {message}", state::NAME);
        std::process::exit(1);
    }
}

/// Starts a line, and prints the questions to ask before it.
fn begin(id: &str, cwd: &std::path::Path, pane: &str) -> Result<(), String> {
    let line = line::Line::begin(id).map_err(|e| e.to_string())?;
    let config = config::Config::load()?;
    let perms = perms::Perms::new(&config, &line);
    for source in perms.open_questions(cwd, !pane.is_empty()) {
        // A directory's name can hold anything but NUL.
        print!("{source}\0{}\0", source.question());
    }
    Ok(())
}

fn remember(id: &str, what: &perms::Source, answer: perms::Answer) -> Result<(), String> {
    let done = match answer {
        perms::Answer::Once => match line::Line::open(id) {
            Some(mut line) => {
                line.once.push(what.to_string());
                line.save()
            }
            None => Ok(()),
        },
        _ => perms::Remembered::change(|all| {
            all.0.insert(what.to_string(), answer);
        }),
    };
    done.map_err(|e| e.to_string())
}
