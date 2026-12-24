//! Which project a directory belongs to.

use std::{
    path::{Path, PathBuf},
    process::{Command, Stdio},
};

/// The main git repository `dir` is in, so every worktree gives the same answer.
/// `dir` itself outside git.
pub fn root(dir: &Path) -> PathBuf {
    let dir = dir.canonicalize().unwrap_or_else(|_| dir.to_path_buf());
    git(&dir, &["rev-parse", "--path-format=absolute", "--git-common-dir"])
        .map(|common| PathBuf::from(common.trim_end()))
        // A bare repository or a submodule has no `.git` directory to step out of.
        .and_then(|common| common.ends_with(".git").then(|| common.parent().map(Path::to_path_buf))?)
        .and_then(|root| root.canonicalize().ok())
        .unwrap_or(dir)
}

/// The top of the working copy `dir` is in, which for a worktree isn't `root`.
pub fn top(dir: &Path) -> Option<PathBuf> {
    let top = git(dir, &["rev-parse", "--show-toplevel"])?;
    PathBuf::from(top.trim_end()).canonicalize().ok()
}

/// Where `path` would be in the main copy of its repository, if it is in a
/// worktree. Answers about the main copy count for its worktrees.
pub fn twin(path: &Path, root: &Path) -> PathBuf {
    let dir = if path.is_dir() { path } else { path.parent().unwrap_or(path) };
    // A worktree can be inside the main copy, so being below `root` settles nothing.
    top(dir)
        .and_then(|top| path.strip_prefix(top).ok().map(|rest| root.join(rest).components().collect()))
        .unwrap_or_else(|| root.to_path_buf())
}

/// Read-only git: no locks taken, no hooks or helpers from the repository run.
pub fn git(dir: &Path, args: &[&str]) -> Option<String> {
    let out = Command::new("git")
        .args(["--no-optional-locks", "-c", "core.fsmonitor=false", "-C"])
        .arg(dir)
        .args(args)
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output()
        .ok()?;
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
