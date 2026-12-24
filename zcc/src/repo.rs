//! Which project a directory belongs to.

use std::{
    ffi::OsString,
    os::unix::ffi::OsStringExt,
    path::{Path, PathBuf},
    process::{Command, Stdio},
};

/// The main copy of the git repository `dir` is in, so every worktree gives the
/// same answer. `dir` itself outside git.
///
/// An answer about one place counts for another here, and `.git` can say anything,
/// so the main copy has to agree that `dir` is a worktree of it.
pub fn root(dir: &Path) -> PathBuf {
    let dir = dir.canonicalize().unwrap_or_else(|_| dir.to_path_buf());
    let Some(top) = top(&dir) else { return dir };
    match main_copy(&top) {
        Some((main, true)) => main,
        _ => top,
    }
}

/// The top of the working copy `dir` is in, which for a worktree isn't `root`.
pub fn top(dir: &Path) -> Option<PathBuf> {
    let dir = dir.canonicalize().ok()?;
    let top = git(&dir, &["rev-parse", "--show-toplevel"])?;
    let top = PathBuf::from(top.trim_end()).canonicalize().ok()?;
    // A repository's settings can name any directory.
    let holder = dir.ancestors().find(|dir| dir.join(".git").symlink_metadata().is_ok())?;
    (holder == top).then_some(top)
}

/// The main copy that `top` says it belongs to, and whether that agrees.
fn main_copy(top: &Path) -> Option<(PathBuf, bool)> {
    let (shared, own) = git_dirs(top)?;
    let (main, right) = if shared.ends_with(".git") {
        (shared.parent()?.to_path_buf(), true)
    } else {
        // A submodule's says where its main copy is. A bare repository has none.
        let settings = shared.join("config");
        let main = git(&shared, &["config", "--file", &settings.to_string_lossy(), "core.worktree"])?;
        let main = shared.join(main.trim_end()).canonicalize().ok()?;
        let right = is_linked(&main) && git_dirs(&main).is_some_and(|dirs| dirs.0 == shared);
        (main, right)
    };
    let listed = || {
        let link = std::fs::read_to_string(own.join("gitdir")).ok()?;
        let link = own.join(link.trim_end()).parent()?.canonicalize().ok()?;
        (own.starts_with(shared.join("worktrees")) && link == top).then_some(())
    };
    let agrees = right && (main == top || listed().is_some());
    Some((main, agrees))
}

/// The git directory a repository's worktrees share, and this one's own.
fn git_dirs(top: &Path) -> Option<(PathBuf, PathBuf)> {
    let dirs = git(top, &["rev-parse", "--path-format=absolute", "--git-common-dir", "--git-dir"])?;
    let mut dirs = dirs.lines().map(|dir| PathBuf::from(dir).canonicalize().ok());
    Some((dirs.next()??, dirs.next()??))
}

/// Whether `dir` is the top of a worktree or a submodule, where `.git` is a file.
pub fn is_linked(dir: &Path) -> bool {
    dir.join(".git").symlink_metadata().is_ok_and(|git| !git.is_dir())
}

/// `path`, and the same place in the main copy if it is in a worktree. A
/// repository can be inside another, such as a submodule in a worktree, so each
/// one around it counts. An answer about any of them is about `path`, but if the
/// main copy doesn't agree (`false`), only a "never" is.
pub fn places(path: &Path) -> Vec<(PathBuf, bool)> {
    let mut places = vec![(path.to_path_buf(), true)];
    let mut next = 0;
    // The limit is for links that lead back to themselves.
    while next < places.len() && places.len() < 20 {
        let (from, sure) = places[next].clone();
        for top in from.ancestors().filter(|dir| is_linked(dir)) {
            let rest = from.strip_prefix(top).unwrap_or(Path::new(""));
            let Some((main, agrees)) = main_copy(top) else { continue };
            let place: PathBuf = main.join(rest).components().collect();
            if !places.iter().any(|(known, _)| *known == place) {
                places.push((place, sure && agrees));
            }
        }
        next += 1;
    }
    places
}

/// Read-only git: no locks taken, and nothing the repository's settings name is
/// run. Allowing a directory is about reading it.
pub fn git(dir: &Path, args: &[&str]) -> Option<String> {
    run(command(dir, args))
}

/// `git status`, which runs the filters of changed files unless they are blank.
pub fn status(dir: &Path, paths: &[&str]) -> Option<String> {
    let mut args = vec!["status", "--short", "--branch", "--untracked-files=normal", "--ignore-submodules=dirty"];
    args.extend(paths);
    let mut status = command(dir, &args);
    let filters = filters(dir)?;
    // Not `-c`, which would split a name with `=` in it.
    status.env("GIT_CONFIG_COUNT", filters.len().to_string());
    for (n, (name, value)) in filters.iter().enumerate() {
        status.env(format!("GIT_CONFIG_KEY_{n}"), name).env(format!("GIT_CONFIG_VALUE_{n}"), value);
    }
    run(status)
}

/// Settings that turn off the filters set by the repository. The user's own, such
/// as Git LFS, are left on. `None` if they can't be listed.
fn filters(dir: &Path) -> Option<Vec<(OsString, &'static str)>> {
    let out = command(dir, &["config", "--includes", "--show-scope", "--name-only", "-z", "--list"]).output().ok()?;
    if !out.status.success() {
        return None;
    }
    // Compared as bytes: a name needn't be text.
    let entries: Vec<&[u8]> = out.stdout.split(|&b| b == 0).collect();
    let mut off = Vec::new();
    for entry in entries.chunks_exact(2) {
        let [scope, name] = entry else { return None };
        let filter = name.strip_suffix(b"clean").or_else(|| name.strip_suffix(b"process"));
        let Some(filter) = filter.filter(|f| f.starts_with(b"filter.")) else { continue };
        if *scope != b"system" && *scope != b"global" {
            off.push((OsString::from_vec(name.to_vec()), ""));
            off.push((OsString::from_vec([filter, b"required"].concat()), "false"));
        }
    }
    Some(off)
}

fn command(dir: &Path, args: &[&str]) -> Command {
    let mut git = Command::new("git");
    git.args(["--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "log.showSignature=false", "-C"])
        .arg(dir)
        .args(args)
        // Set in the shell, these would answer for every directory.
        .env_remove("GIT_DIR")
        .env_remove("GIT_WORK_TREE")
        .env_remove("GIT_COMMON_DIR")
        .env_remove("GIT_INDEX_FILE")
        // Nothing is fetched to fill in a partial clone.
        .env("GIT_NO_LAZY_FETCH", "1")
        .stdin(Stdio::null())
        .stderr(Stdio::null());
    git
}

fn run(mut git: Command) -> Option<String> {
    let out = git.output().ok()?;
    out.status.success().then(|| String::from_utf8_lossy(&out.stdout).into_owned())
}

/// `path` as people write it, with `~` for home.
pub fn tilde(path: &Path) -> String {
    match path.strip_prefix(crate::state::home()) {
        Ok(rest) if rest.as_os_str().is_empty() => "~".into(),
        Ok(rest) => format!("~/{}", rest.display()),
        Err(_) => path.display().to_string(),
    }
}
