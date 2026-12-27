//! One request from the shell: wait for a pause in typing, ask the model, let it
//! look things up, and print a reply.

use crate::{
    clean::{Clean, Secrets},
    config::Config,
    context::{self, Request},
    history,
    line::{Line, Turn},
    lookup::{Found, Need},
    models::{self, Answer, Program},
    perms::{Access, Perms, Source},
    prompt::{self, Now, Prompt, Reply},
};
use std::{
    io::Write,
    os::fd::{FromRawFd, OwnedFd},
    time::Duration,
};
use tokio::signal::unix::{SignalKind, signal};

/// How many times the model may look things up before it has to answer.
const ROUNDS: usize = 3;
/// Commands from history sent with the line, without being asked for.
const MATCHES: usize = 8;

/// What the shell is told.
enum Told {
    Commands(Vec<String>),
    Say(String),
    Ask(Source),
}

pub fn run() {
    let runtime = tokio::runtime::Builder::new_current_thread().enable_all().build().expect("a runtime");
    runtime.block_on(async {
        // The shell sends TERM when more is typed. Leaving the select drops the
        // request, which stops any program it started.
        let mut stops = [SignalKind::terminate(), SignalKind::interrupt(), SignalKind::hangup()]
            .map(|kind| signal(kind).expect("a signal handler"));
        let [term, int, hup] = &mut stops;
        tokio::select! {
            _ = request() => {}
            _ = term.recv() => {}
            _ = int.recv() => {}
            _ = hup.recv() => {}
        }
    });
}

async fn request() {
    let Ok(mut request) = Request::read(std::io::stdin().lock()) else { return };
    tokio::time::sleep(Duration::from_millis(request.delay_ms)).await;
    let config = match Config::load() {
        Ok(config) => config,
        Err(message) => return print(&["err", &message]),
    };
    request.own = config.context.own_history;
    request.current_pane = config.context.current_pane;
    // The line may have been run or left during the pause.
    let Some(mut line) = Line::open(&request.line) else { return };
    let mut running = Vec::new();
    let told = answer(&request, &config, &mut line, &mut running).await;
    if let Err(message) = &told {
        line.errors.push(message.clone());
    }
    let _ = line.save();
    match told {
        Ok(Told::Commands(list)) => {
            let mut records = vec!["ok"];
            records.extend(list.iter().map(String::as_str));
            print(&records);
        }
        Ok(Told::Say(message)) => print(&["say", &message]),
        Ok(Told::Ask(source)) => print(&["ask", &source.to_string(), &source.question()]),
        Err(message) => print(&["err", &message]),
    }
    // Programs are stopped here, once the reply is on screen.
    drop(running);
}

/// Prints NUL-terminated records and closes stdout, which the shell waits for.
fn print(records: &[&str]) {
    let mut bytes = Vec::new();
    for record in records {
        bytes.extend(record.bytes().filter(|&b| b != 0));
        bytes.push(0);
    }
    let mut out = std::io::stdout().lock();
    let _ = out.write_all(&bytes).and_then(|_| out.flush());
    // SAFETY: nothing is written to stdout after this.
    drop(unsafe { OwnedFd::from_raw_fd(libc::STDOUT_FILENO) });
}

async fn answer(
    request: &Request,
    config: &Config,
    line: &mut Line,
    running: &mut Vec<Program>,
) -> Result<Told, String> {
    let (typed, secrets) = Clean::line(&request.buffer);
    let perms = Perms::new(config, line);

    // Lookups that were waiting for a question to be answered. The context was
    // gathered before that answer, so it is gathered again.
    let waiting = line.pending.take().filter(|(text, _)| *text == typed).map(|(_, needs)| needs);
    if waiting.is_some() {
        line.context = None;
    }
    if line.context.is_none() {
        line.context = Some(context::gather(request, config, &perms));
    }
    let accepted = Clean::new(&request.accepted);
    if !accepted.is_empty() && !matches!(line.turns.last(), Some(Turn::Took(t)) if *t == accepted) {
        line.turns.push(Turn::Took(accepted));
    }
    // Saved now, so the next request can use it if this one is stopped.
    let _ = line.save();

    let mut looked = false;
    if let Some(needs) = waiting {
        if let Some(source) = look(&needs, request, &perms, line) {
            line.pending = Some((typed, needs));
            return Ok(Told::Ask(source));
        }
        looked = true;
    }

    let global = perms.check(&Source::GlobalHistory) == Access::Yes;
    let matches = Clean::new(&history::search(request.history(global), &request.buffer, MATCHES).join("\n"));
    let deep = request.deep || request.refine || (request.more && config.deep_on_more);
    // Background refine solves the current buffer fresh without anchoring on
    // the fast model's guess for the same text, while still deduplicating against
    // what is already shown.
    let mut prompt_line = if request.refine {
        let mut copy = Line::default();
        copy.context = line.context.clone();
        copy.turns = line
            .turns
            .iter()
            .filter(|t| !matches!(t, Turn::Asked { typed: prev, .. } if *prev == typed))
            .cloned()
            .collect();
        Some(copy)
    } else {
        None
    };
    for round in 0..=ROUNDS {
        let now = Now { typed: &typed, matches: &matches, more: request.more, last: round == ROUNDS };
        let view = prompt_line.as_ref().unwrap_or(line);
        let prompt = prompt::build(view, &now, config.suggestions, config.context.lookups);
        let spec = if deep {
            &config.models.deep
        } else if looked {
            &config.models.lookup
        } else {
            &config.models.suggest
        };
        let Answer { text, call, program } = models::ask(config, spec, &prompt).await?;
        trace(spec, &prompt, &text);
        line.calls.push(call);
        running.extend(program);
        match prompt::read(&text) {
            Some(Reply::Need(needs)) if config.context.lookups && round < ROUNDS => {
                let target = prompt_line.as_mut().unwrap_or(line);
                if let Some(source) = look(&needs, request, &perms, target) {
                    if request.refine {
                        // Never hijack Tab with a mid-line permission prompt during background refine.
                        return Ok(Told::Commands(Vec::new()));
                    }
                    line.pending = Some((typed, needs));
                    return Ok(Told::Ask(source));
                }
                if prompt_line.is_none() {
                    let _ = line.save();
                }
                looked = true;
            }
            Some(Reply::Commands(raw)) => {
                let (shown, commands) = usable(raw, &secrets, request, line);
                if !request.refine || !shown.is_empty() {
                    line.turns.push(Turn::Asked { typed, suggested: shown, said: None });
                }
                return Ok(Told::Commands(commands));
            }
            Some(Reply::Say(text)) => {
                if request.refine {
                    return Ok(Told::Commands(Vec::new()));
                }
                let said = Clean::new(&prompt::message(&text));
                line.turns.push(Turn::Asked { typed, suggested: Vec::new(), said: Some(said.clone()) });
                return Ok(Told::Say(said.into()));
            }
            Some(Reply::Need(_)) => {
                if request.refine {
                    return Ok(Told::Commands(Vec::new()));
                }
                return Ok(Told::Say("couldn't find enough to answer".into()));
            }
            None => return Err("the model's reply made no sense".into()),
        }
    }
    unreachable!("the last round returns")
}

/// Looks everything up and adds it to the line, unless something needs the
/// user's permission first.
fn look(needs: &[Need], request: &Request, perms: &Perms, line: &mut Line) -> Option<Source> {
    let mut turns = Vec::new();
    for need in needs.iter().take(6) {
        match need.look(request, perms) {
            Found::Ask(source) => return Some(source),
            Found::Text(found) => turns.push(Turn::Looked { what: Clean::new(&need.describe()), found }),
        }
    }
    line.turns.extend(turns);
    None
}

/// The suggestions worth showing, as the model wrote them and with the user's
/// secrets put back.
fn usable(raw: Vec<String>, secrets: &Secrets, request: &Request, line: &Line) -> (Vec<Clean>, Vec<String>) {
    let (mut shown, mut commands): (Vec<Clean>, Vec<String>) = Default::default();
    // A space at the start keeps a line out of history, so it has to stay.
    let typed = &request.buffer;
    let indent = &typed[..typed.len() - typed.trim_start().len()];
    for text in raw.iter().filter_map(|text| prompt::command(text)) {
        let restored = secrets.restore(&text);
        if has_unresolved_secret(&restored) {
            continue;
        }
        let command = format!("{indent}{restored}");
        let clean = Clean::new(&text);
        let dedup = request.more || request.refine;
        let repeat = commands.contains(&command) || (dedup && line.suggested().any(|s| *s == clean));
        if !repeat && command != typed.trim_end() {
            shown.push(clean);
            commands.push(command);
        }
    }
    (shown, commands)
}

fn has_unresolved_secret(text: &str) -> bool {
    let mut rest = text;
    while let Some((_, after)) = rest.split_once("<secret-") {
        if let Some((digits, _)) = after.split_once('>')
            && !digits.is_empty()
            && digits.bytes().all(|b| b.is_ascii_digit())
        {
            return true;
        }
        rest = after;
    }
    false
}

/// Appends each exchange to the file named in `ZCC_TRACE`, for tests and evals.
fn trace(spec: &str, prompt: &Prompt, reply: &str) {
    let Some(path) = std::env::var_os("ZCC_TRACE") else { return };
    let entry = serde_json::json!({
        "model": spec, "system": prompt.system.as_str(), "user": prompt.user.as_str(), "reply": reply,
    });
    let _ = crate::state::append(path.as_ref(), format!("{entry}\n").as_bytes());
}
