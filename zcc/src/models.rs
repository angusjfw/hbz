//! Sends a prompt to the model named in the config and returns what it said.
//!
//! Error messages never hold any of the prompt or the reply, so they can be logged.

use crate::{
    config::{Config, Provider},
    cost,
    line::Call,
    prompt::Prompt,
    state,
};
use anthropic::{
    CallError, ClientBuilder,
    error::ApiErrorKind,
    types::messages::{
        CacheControl, EffortLevel, MessageCreateParams, MessageParam, OutputConfig, StopReason, TextBlockParam,
    },
};
use serde_json::{Value, json};
use std::{
    io::Write,
    os::fd::AsRawFd,
    process::Stdio,
    sync::OnceLock,
    time::{Duration, Instant},
};
use tokio::{
    io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader},
    process::{Child, Command},
};

const MAX_TOKENS: i64 = 4000;

pub struct Answer {
    pub text: String,
    pub call: Call,
    /// Still shutting down. Dropping it waits for that, so do it once the
    /// suggestion is on screen.
    pub program: Option<Program>,
}

#[derive(Default)]
struct Usage {
    replied: String,
    input: u64,
    cached: u64,
    output: u64,
    /// If the provider says.
    usd: Option<f64>,
}

type Outcome = Result<(String, Usage, Option<Program>), String>;

pub async fn ask(config: &Config, spec: &str, prompt: &Prompt) -> Result<Answer, String> {
    let (name, provider, model) = config.resolve(spec)?;
    let limit = Duration::from_millis(config.timeout_ms);
    if config.record.cost {
        cost::started(spec);
    }
    let started = Instant::now();
    let work = async {
        match &provider {
            Provider::Claude { program, effort } => claude(program, effort, &model, prompt).await,
            Provider::Anthropic { url, key_env, effort } => anthropic(url, key_env, effort, &model, prompt, limit).await,
            Provider::Ollama { url, key_env, think } => {
                ollama(&name, url, key_env.as_deref(), *think, &model, prompt).await
            }
            Provider::OpenAi { url, key_env, reasoning_effort } => {
                openai(&name, url, key_env.as_deref(), reasoning_effort.as_deref(), &model, prompt).await
            }
            Provider::Command { argv } => command(argv, &model, prompt).await,
        }
    };
    let (text, usage, program) = tokio::time::timeout(limit, work)
        .await
        .map_err(|_| format!("no reply from {spec} in {}s", config.timeout_ms.div_ceil(1000)))??;
    if config.record.cost {
        cost::replied(spec, usage.input, usage.cached, usage.output, usage.usd);
    }
    let call = Call {
        model: spec.to_string(),
        replied: usage.replied,
        ms: started.elapsed().as_millis() as u64,
        input: usage.input,
        cached: usage.cached,
        output: usage.output,
    };
    Ok(Answer { text, call, program })
}

/// A program and everything it started, stopped together when this is dropped.
///
/// It gets a session of its own: a job in the background of the user's shell is
/// suspended if it touches the terminal.
pub struct Program(Child);

impl Program {
    fn start(command: &mut Command, name: &str) -> Result<Program, String> {
        command.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
        // SAFETY: setsid is safe to call between fork and exec.
        unsafe {
            command.pre_exec(|| match libc::setsid() {
                -1 => Err(std::io::Error::last_os_error()),
                _ => Ok(()),
            });
        }
        command.spawn().map(Program).map_err(|e| match e.kind() {
            std::io::ErrorKind::NotFound => format!("`{name}` isn't installed"),
            kind => format!("can't run `{name}`: {kind}"),
        })
    }

    fn signal(&self, signal: i32) {
        if let Some(pid) = self.0.id() {
            // SAFETY: only sends a signal. The child leads its own group and
            // hasn't been waited for, so the ID is still its own.
            unsafe { libc::killpg(pid as i32, signal) };
        }
    }
}

impl Drop for Program {
    fn drop(&mut self) {
        self.signal(libc::SIGTERM);
        for _ in 0..100 {
            match self.0.try_wait() {
                Ok(None) => std::thread::sleep(Duration::from_millis(5)),
                _ => return,
            }
        }
        self.signal(libc::SIGKILL);
        let _ = self.0.try_wait();
    }
}

/// The `claude` program with its tools, settings and project files turned off,
/// so all it knows is the prompt.
async fn claude(program: &str, effort: &str, model: &str, prompt: &Prompt) -> Outcome {
    // The rules and context go in the system prompt, which is cached from one run
    // to the next, and over a pipe, since arguments show in `ps`.
    let (reader, mut writer) = std::io::pipe().map_err(|e| format!("can't make a pipe: {}", e.kind()))?;
    let fd = reader.as_raw_fd();
    let mut command = Command::new(program);
    command
        .args(["-p", "--model", model, "--effort", effort, "--system-prompt-file"])
        .arg(format!("/dev/fd/{fd}"))
        .args(["--tools", "", "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands"])
        .args(["--no-session-persistence", "--verbose"])
        .args(["--input-format", "stream-json", "--output-format", "stream-json"])
        .env_clear()
        .envs(std::env::vars_os().filter(|(name, _)| name.to_str().is_some_and(claude_may_see)))
        .env("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "1")
        .current_dir(state::dir());
    // SAFETY: fcntl is safe to call between fork and exec, and `reader` is open
    // until after the spawn.
    unsafe {
        command.pre_exec(move || match libc::fcntl(fd, libc::F_SETFD, 0) {
            -1 => Err(std::io::Error::last_os_error()),
            _ => Ok(()),
        });
    }
    let mut running = Program::start(&mut command, program)?;
    drop(reader);
    let system = prompt.system.to_string();
    // More than a pipe holds, so it can't be written before the program reads.
    std::thread::spawn(move || writer.write_all(system.as_bytes()));

    let message = json!({
        "type": "user",
        "message": {"role": "user", "content": [{"type": "text", "text": prompt.user.as_str()}]},
    });
    // Kept open until there is a result: closing it can end the run early.
    let mut stdin = running.0.stdin.take().expect("stdin is piped");
    let _ = stdin.write_all(format!("{message}\n").as_bytes()).await;
    let _ = stdin.flush().await;

    let mut lines = BufReader::new(running.0.stdout.take().expect("stdout is piped")).lines();
    while let Ok(Some(line)) = lines.next_line().await {
        let Ok(event) = serde_json::from_str::<Value>(&line) else { continue };
        if event["type"] != "result" {
            continue;
        }
        if event["is_error"] == true {
            let status = event["api_error_status"].as_u64();
            return Err(match status {
                Some(401 | 403) => "`claude` isn't logged in".into(),
                Some(status) => http_error("claude", status as u16),
                None => "`claude` failed; try running it by hand".into(),
            });
        }
        let count = |name: &str| event["usage"][name].as_u64().unwrap_or(0);
        let cached = count("cache_read_input_tokens");
        let models = event["modelUsage"].as_object();
        let usage = Usage {
            replied: models.map(|m| m.keys().cloned().collect::<Vec<_>>().join(" ")).unwrap_or_default(),
            input: count("input_tokens") + count("cache_creation_input_tokens") + cached,
            cached,
            output: count("output_tokens"),
            usd: event["total_cost_usd"].as_f64(),
        };
        return Ok((event["result"].as_str().unwrap_or("").to_string(), usage, Some(running)));
    }
    Err("`claude` stopped without replying; try running it by hand".into())
}

/// What `claude` needs to find its login and the network. Nothing else is
/// passed on: API keys in the environment would change who pays.
fn claude_may_see(name: &str) -> bool {
    const NAMES: [&str; 14] = [
        "HOME", "USER", "LOGNAME", "PATH", "SHELL", "TMPDIR", "LANG", "TERM", "XDG_CONFIG_HOME", "CLAUDE_CONFIG_DIR",
        "CLAUDE_CODE_OAUTH_TOKEN", "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE", "SSL_CERT_DIR",
    ];
    NAMES.contains(&name)
        || name.starts_with("LC_")
        || ["HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY"].iter().any(|p| p.eq_ignore_ascii_case(name))
}

/// The Claude API. If no other key was named, the SDK also looks for a login made
/// with `ant auth login`.
async fn anthropic(url: &str, key_env: &str, effort: &str, model: &str, prompt: &Prompt, limit: Duration) -> Outcome {
    let builder = match std::env::var(key_env) {
        Ok(key) if !key.is_empty() => ClientBuilder::new().api_key(key),
        _ if key_env == "ANTHROPIC_API_KEY" => ClientBuilder::from_env(),
        // Not another key in its place: that could be someone else's bill.
        _ => return Err(format!("no Claude API key: set {key_env}")),
    };
    let client = builder
        .base_url(url)
        .timeout(limit)
        .max_retries(1)
        .build()
        .map_err(|_| format!("no Claude API key: set {key_env} or run `ant auth login`"))?;
    let effort = EffortLevel::try_from(effort).map_err(|_| format!("`{effort}` isn't an effort level"))?;
    let system = TextBlockParam::new(prompt.system.as_str()).cache_control(CacheControl::ephemeral());
    let params = MessageCreateParams::new(model, [MessageParam::user(prompt.user.as_str())], MAX_TOKENS)
        .system([system])
        .output_config(OutputConfig::new().effort(effort));
    let message = client.messages().create(params).await.map_err(|e| match e {
        CallError::Api(e) => match e.kind() {
            ApiErrorKind::Authentication => format!("the Claude API refused the key in {key_env}"),
            _ => http_error("the Claude API", e.status().as_u16()),
        },
        CallError::Timeout(_) => "the Claude API took too long".into(),
        CallError::Connection(_) => "can't reach the Claude API".into(),
        CallError::Request(_) => format!("no Claude API key: set {key_env} or run `ant auth login`"),
        _ => "the Claude API sent something unreadable".to_string(),
    })?;
    if message.stop_reason == Some(StopReason::Refusal) {
        return Err("the model declined to answer".into());
    }
    let u = &message.usage;
    let cached = u.cache_read_input_tokens.unwrap_or(0);
    let usage = Usage {
        replied: message.model.to_string(),
        input: (u.input_tokens + u.cache_creation_input_tokens.unwrap_or(0) + cached) as u64,
        cached: cached as u64,
        output: u.output_tokens as u64,
        usd: None,
    };
    Ok((message.text(), usage, None))
}

fn http() -> &'static reqwest::Client {
    static CLIENT: OnceLock<reqwest::Client> = OnceLock::new();
    CLIENT.get_or_init(reqwest::Client::new)
}

/// Ollama's own API, on this machine or in its cloud.
async fn ollama(who: &str, url: &str, key_env: Option<&str>, think: bool, model: &str, prompt: &Prompt) -> Outcome {
    let mut request = http().post(format!("{}/api/chat", url.trim_end_matches('/'))).json(&json!({
        "model": model,
        "stream": false,
        "think": think,
        "messages": [
            {"role": "system", "content": prompt.system.as_str()},
            {"role": "user", "content": prompt.user.as_str()},
        ],
    }));
    if let Some(name) = key_env {
        let key = std::env::var(name)
            .ok()
            .filter(|k| !k.is_empty())
            .ok_or_else(|| format!("no {who} key: set {name}"))?;
        request = request.bearer_auth(key);
    }
    let response = request.send().await.map_err(|_| format!("can't reach {who}"))?;
    let status = response.status().as_u16();
    if status != 200 {
        return Err(match status {
            404 => format!("{who} has no model `{model}`"),
            _ => http_error(who, status),
        });
    }
    let body: Value = response.json().await.map_err(|_| format!("{who} sent something unreadable"))?;
    let text = message_text(&body["message"]).ok_or_else(|| format!("{who} sent something unreadable"))?;
    let count = |name: &str| body[name].as_u64().unwrap_or(0);
    let cached = count("prompt_eval_cached_count");
    let usage = Usage {
        replied: body["model"].as_str().unwrap_or("").to_string(),
        input: count("prompt_eval_count").max(cached),
        cached,
        output: count("eval_count"),
        usd: None,
    };
    Ok((text.to_string(), usage, None))
}

/// Any OpenAI-compatible chat completions API.
async fn openai(
    who: &str,
    url: &str,
    key_env: Option<&str>,
    reasoning_effort: Option<&str>,
    model: &str,
    prompt: &Prompt,
) -> Outcome {
    let mut payload = json!({
        "model": model,
        "messages": [
            {"role": "system", "content": prompt.system.as_str()},
            {"role": "user", "content": prompt.user.as_str()},
        ],
    });
    if let Some(effort) = reasoning_effort {
        payload["reasoning_effort"] = json!(effort);
    }
    let mut request = http().post(format!("{}/chat/completions", url.trim_end_matches('/'))).json(&payload);
    if let Some(name) = key_env {
        let key = std::env::var(name)
            .ok()
            .filter(|k| !k.is_empty())
            .ok_or_else(|| format!("no {who} key: set {name}"))?;
        request = request.bearer_auth(key);
    }
    let response = request.send().await.map_err(|_| format!("can't reach {who}"))?;
    let status = response.status().as_u16();
    if status != 200 {
        return Err(match status {
            404 => format!("{who} has no model `{model}`"),
            _ => http_error(who, status),
        });
    }
    let body: Value = response.json().await.map_err(|_| format!("{who} sent something unreadable"))?;
    let message = &body["choices"][0]["message"];
    if message["refusal"].as_str().is_some_and(|s| !s.is_empty()) {
        return Err("the model declined to answer".into());
    }
    let text = message_text(message).ok_or_else(|| format!("{who} sent something unreadable"))?;
    let u = &body["usage"];
    let cached = u["prompt_tokens_details"]["cached_tokens"]
        .as_u64()
        .or_else(|| u["prompt_cache_hit_tokens"].as_u64())
        .unwrap_or(0);
    let usage = Usage {
        replied: body["model"].as_str().unwrap_or("").to_string(),
        input: u["prompt_tokens"].as_u64().unwrap_or(0),
        cached,
        output: u["completion_tokens"].as_u64().unwrap_or(0),
        usd: None,
    };
    Ok((text, usage, None))
}

/// Reads the reply text from an Ollama or OpenAI message. Some reasoning models
/// emit native `tool_calls` with empty or prose `content` even when no `tools`
/// schema was sent; translate recognized lookup calls into `{"need": [...]}`.
fn message_text(message: &Value) -> Option<String> {
    let content = message["content"].as_str();
    if let Some(text) = content
        && !text.trim().is_empty()
        && crate::prompt::read(text).is_some()
    {
        return Some(text.to_string());
    }
    if let Some(needs) = tool_calls_to_needs(&message["tool_calls"]) {
        return Some(json!({ "need": needs }).to_string());
    }
    content.map(str::to_string)
}

fn tool_calls_to_needs(calls: &Value) -> Option<Vec<Value>> {
    let list = calls.as_array()?;
    let mut needs = Vec::new();
    for call in list {
        let func = &call["function"];
        let Some(name) = func["name"].as_str() else { continue };
        let args = match &func["arguments"] {
            Value::Object(_) => func["arguments"].clone(),
            Value::String(s) => serde_json::from_str::<Value>(s).unwrap_or_else(|_| Value::String(s.clone())),
            _ => Value::Null,
        };
        if let Some(need) = translate_tool_call(name, &args) {
            needs.push(need);
        }
    }
    (!needs.is_empty()).then_some(needs)
}

fn translate_tool_call(name: &str, args: &Value) -> Option<Value> {
    let pick = |keys: &[&str]| -> Option<String> {
        if let Some(s) = args.as_str() {
            return (!s.trim().is_empty()).then(|| s.trim().to_string());
        }
        let map = args.as_object()?;
        for k in keys {
            if let Some(v) = map.get(*k) {
                if let Some(s) = v.as_str()
                    && !s.trim().is_empty()
                {
                    return Some(s.trim().to_string());
                }
                if let Some(n) = v.as_u64() {
                    return Some(n.to_string());
                }
            }
        }
        None
    };
    let first_str = || -> Option<String> {
        if let Some(s) = args.as_str() {
            return (!s.trim().is_empty()).then(|| s.trim().to_string());
        }
        args.as_object()?.values().find_map(|v| v.as_str()).map(|s| s.trim().to_string()).filter(|s| !s.is_empty())
    };

    match name {
        "read" => {
            let path = pick(&["path", "file", "filename", "read"]).or_else(first_str)?;
            let start = pick(&["start", "start_line", "from", "line"]);
            let end = pick(&["end", "end_line", "to"]);
            let range = pick(&["range", "lines"]);
            let spec = if let Some(r) = range {
                format!("{path}:{r}")
            } else if let (Some(s), Some(e)) = (start.as_deref(), end.as_deref()) {
                format!("{path}:{s}-{e}")
            } else if let Some(s) = start {
                format!("{path}:{s}")
            } else {
                path
            };
            Some(json!({ "read": spec }))
        }
        "grep" => {
            let pattern = pick(&["pattern", "query", "regex", "search", "text", "grep"]).or_else(first_str)?;
            let path = pick(&["path", "dir", "directory", "file"]);
            match path {
                Some(p) => Some(json!({ "grep": { "pattern": pattern, "path": p } })),
                None => Some(json!({ "grep": pattern })),
            }
        }
        "list" => {
            let dir = pick(&["dir", "path", "directory", "list"]).or_else(first_str).unwrap_or_else(|| ".".into());
            Some(json!({ "list": dir }))
        }
        "find" => {
            let pattern = pick(&["pattern", "name", "glob", "find"]).or_else(first_str)?;
            let dir = pick(&["dir", "path", "directory"]);
            let spec = match dir {
                Some(d) if !pattern.contains('/') => format!("{}/{}", d.trim_end_matches('/'), pattern),
                _ => pattern,
            };
            Some(json!({ "find": spec }))
        }
        "history" => {
            let query = pick(&["query", "words", "pattern", "search", "history"]).or_else(first_str)?;
            Some(json!({ "history": query }))
        }
        "pane" => {
            let target = pick(&["id", "pane", "target"]).or_else(first_str)?;
            let query = pick(&["pattern", "query", "search"]);
            let start = pick(&["start", "start_line", "from"]);
            let end = pick(&["end", "end_line", "to"]);
            let range = pick(&["range", "lines"]);
            let spec = if let Some(q) = query {
                let q = q.strip_prefix('/').unwrap_or(&q);
                format!("{target} /{q}")
            } else if let Some(r) = range {
                format!("{target}:{r}")
            } else if let (Some(s), Some(e)) = (start.as_deref(), end.as_deref()) {
                format!("{target}:{s}-{e}")
            } else if let Some(s) = start {
                format!("{target}:{s}")
            } else {
                target
            };
            Some(json!({ "pane": spec }))
        }
        "man" => {
            let cmd = pick(&["name", "command", "page", "man"]).or_else(first_str)?;
            let about = pick(&["words", "query", "topic", "search", "section"]);
            let spec = match about {
                Some(w) => format!("{cmd} {w}"),
                None => cmd,
            };
            Some(json!({ "man": spec }))
        }
        _ => None,
    }
}

fn http_error(who: &str, status: u16) -> String {
    match status {
        401 | 403 => format!("{who} refused the key"),
        404 => format!("{who} doesn't have that model"),
        429 => format!("{who} says you are over a limit; try again later"),
        500.. => format!("{who} is having trouble (HTTP {status})"),
        _ => format!("{who} rejected the request (HTTP {status})"),
    }
}

/// Any other program: the prompt on stdin, the reply on stdout, the model's name
/// in `ZCC_MODEL`.
async fn command(argv: &[String], model: &str, prompt: &Prompt) -> Outcome {
    let (name, args) = argv.split_first().ok_or("a command provider needs `argv`")?;
    let mut running = Program::start(Command::new(name).args(args).env("ZCC_MODEL", model), name)?;
    let mut stdin = running.0.stdin.take().expect("stdin is piped");
    let mut stdout = running.0.stdout.take().expect("stdout is piped");
    let input = format!("{}\n{}\n", prompt.system, prompt.user);
    let mut bytes = Vec::new();
    let write = async move {
        let _ = stdin.write_all(input.as_bytes()).await;
    };
    let (_, read) = tokio::join!(write, stdout.read_to_end(&mut bytes));
    let status = running.0.wait().await;
    if read.is_err() || !status.is_ok_and(|s| s.success()) {
        return Err(format!("`{name}` failed"));
    }
    Ok((String::from_utf8_lossy(&bytes).into_owned(), Usage::default(), None))
}
