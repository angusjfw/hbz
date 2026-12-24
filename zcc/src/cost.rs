//! What the models have used: totals for each day and model, and nothing about
//! the lines they were for. So it counts every request, recorded or not.

use crate::state;
use serde::{Deserialize, Serialize};
use std::{collections::BTreeMap, io, path::PathBuf};

#[derive(Serialize, Deserialize, Default, Clone, Debug, PartialEq)]
#[serde(default)]
struct Tally {
    /// Counted as they start: one that is stopped may still be charged for.
    requests: u64,
    replies: u64,
    /// Replies that came with a price.
    priced: u64,
    input: u64,
    cached: u64,
    output: u64,
    usd: f64,
}

impl Tally {
    fn add(&mut self, other: &Tally) {
        self.requests += other.requests;
        self.replies += other.replies;
        self.priced += other.priced;
        self.input += other.input;
        self.cached += other.cached;
        self.output += other.output;
        self.usd += other.usd;
    }

    fn row(&self, name: &str) -> String {
        let usd = match self.usd {
            _ if self.priced == 0 => "-".to_string(),
            usd if usd < 1.0 => format!("${usd:.4}"),
            usd => format!("${usd:.2}"),
        };
        format!("{name:<28} {:>8} {:>12} {:>12} {:>10} {usd:>10}", self.requests, self.input, self.cached, self.output)
    }
}

/// By day, then by model as the config names it.
type Days = BTreeMap<String, BTreeMap<String, Tally>>;

fn file() -> PathBuf {
    state::dir().join("cost.json")
}

fn change(model: &str, edit: impl FnOnce(&mut Tally)) -> io::Result<()> {
    let _lock = state::lock()?;
    let mut days: Days = state::read_json(&file());
    edit(days.entry(day(state::now())).or_default().entry(model.to_string()).or_default());
    state::write_json(&file(), &days)
}

// A total that can't be kept is no reason to fail a request.

pub fn started(model: &str) {
    let _ = change(model, |t| t.requests += 1);
}

pub fn replied(model: &str, input: u64, cached: u64, output: u64, usd: Option<f64>) {
    let reply = Tally { requests: 0, replies: 1, priced: usd.is_some() as u64, input, cached, output, usd: usd.unwrap_or(0.0) };
    let _ = change(model, |t| t.add(&reply));
}

/// The date here, as 2026-01-31, so dates sort as text.
fn day(secs: u64) -> String {
    let secs = secs as libc::time_t;
    // SAFETY: a zeroed tm is valid, and both pointers are to locals.
    let tm = unsafe {
        let mut tm = std::mem::zeroed::<libc::tm>();
        libc::localtime_r(&secs, &mut tm);
        tm
    };
    format!("{:04}-{:02}-{:02}", tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday)
}

fn total<'a>(tallies: impl Iterator<Item = &'a Tally>) -> Tally {
    tallies.fold(Tally::default(), |mut sum, t| {
        sum.add(t);
        sum
    })
}

pub fn show(json: bool) -> Result<(), String> {
    let days: Days = state::read_json(&file());
    if json {
        println!("{}", serde_json::to_string_pretty(&days).map_err(|e| e.to_string())?);
    } else if days.is_empty() {
        println!("nothing used yet");
    } else {
        println!("{}", report(&days, state::now()));
    }
    Ok(())
}

fn report(days: &Days, now: u64) -> String {
    let since = |n: u64| day(now.saturating_sub((n - 1) * 24 * 60 * 60));
    let period = |from: String| total(days.range(from..).flat_map(|(_, models)| models.values()));
    let all = period(String::new());

    let header = ["requests", "tokens in", "from cache", "out", "cost"];
    let mut lines = vec![format!("{:<28} {:>8} {:>12} {:>12} {:>10} {:>10}", "", header[0], header[1], header[2], header[3], header[4])];
    lines.push(period(since(1)).row("today"));
    lines.push(period(since(7)).row("last 7 days"));
    lines.push(period(since(30)).row("last 30 days"));
    lines.push(all.row(&format!("since {}", days.keys().next().map_or("", String::as_str))));

    let mut models: BTreeMap<&str, Tally> = BTreeMap::new();
    for (model, tally) in days.values().flatten() {
        models.entry(model).or_default().add(tally);
    }
    if models.len() > 1 {
        lines.push(String::new());
        lines.extend(models.iter().map(|(model, tally)| tally.row(model)));
    }

    lines.push(String::new());
    if all.priced > 0 {
        lines.push("Cost is what `claude` reports, at API prices. A subscription isn't charged it.".into());
    }
    if all.replies > all.priced {
        lines.push(format!("Not in the cost: {} from models that don't report one.", replies(all.replies - all.priced)));
    }
    if all.requests > all.replies {
        let n = all.requests - all.replies;
        let what = if n == 1 { "1 request that was" } else { &format!("{n} requests that were") };
        lines.push(format!("Not in the tokens or cost: {what} stopped or failed."));
    }
    lines.join("\n").trim_end().to_string()
}

fn replies(n: u64) -> String {
    if n == 1 { "1 reply".into() } else { format!("{n} replies") }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn each_period_adds_up_its_own_days() {
        let now = 1_800_000_000;
        let ago = |days: u64| day(now - days * 24 * 60 * 60);
        let tally = |usd| Tally { requests: 1, replies: 1, priced: 1, input: 10, cached: 5, output: 2, usd };
        let days: Days = [(0, 0.001), (6, 0.02), (7, 0.3), (29, 4.0), (30, 50.0)]
            .map(|(n, usd)| (ago(n), BTreeMap::from([("m".to_string(), tally(usd))])))
            .into();
        let report = report(&days, now);
        let costs: Vec<&str> = report.lines().skip(1).take(4).map(|l| l.split_whitespace().last().unwrap()).collect();
        assert_eq!(costs, ["$0.0010", "$0.0210", "$4.32", "$54.32"]);
    }
}
