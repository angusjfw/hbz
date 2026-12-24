mod config;
mod init;
mod state;

use clap::{Parser, Subcommand};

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
}

#[derive(Clone, clap::ValueEnum)]
enum Shell {
    Zsh,
}

fn main() {
    let cli = Cli::parse();
    let result = match cli.command {
        Command::Init { shell: Shell::Zsh } => {
            config::Config::load().and_then(|c| init::zsh(&c)).map(|s| print!("{s}"))
        }
    };
    if let Err(message) = result {
        eprintln!("{}: {message}", state::NAME);
        std::process::exit(1);
    }
}
