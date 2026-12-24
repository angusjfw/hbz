//! Which project a directory belongs to.

use std::{
    path::{Path, PathBuf},
    process::{Command, Stdio},
};

/// The main copy of the git repository `dir` is in, so every worktree gives the
/// same answer. `dir` itself outside git.
///
/// An answer about one place counts for another here, and `.git` can say anything,
/// so the main copy has to agree.
pub fn root(dir: &Path) -> PathBuf {
    let dir = dir.canonicalize().unwrap_or_else(|_| dir.to_path_buf());
    let Some(top) = top(&dir) else { return dir };
    main_copy(&top).unwrap_or(top)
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

fn main_copy(top: &Path) -> Option<PathBuf> {
    let (shared, own) = git_dirs(top)?;
    let main = if shared.ends_with(".git") {
        shared.parent()?.to_path_buf()
    } else {
        // A submodule's says where its main copy is. A bare repository has none.
        let settings = shared.join("config");
        let main = git(&shared, &["config", "--file", &settings.to_string_lossy(), "core.worktree"])?;
        let main = shared.join(main.trim_end()).canonicalize().ok()?;
        (is_linked(&main) && git_dirs(&main)?.0 == shared).then_some(main)?
    };
    let listed = || {
        let link = std::fs::read_to_string(own.join("gitdir")).ok()?;
        let link = own.join(link.trim_end()).parent()?.canonicalize().ok()?;
        (own.starts_with(shared.join("worktrees")) && link == top).then_some(())
    };
    (main == top || listed().is_some()).then_some(main)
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
/// one around it counts. An answer about any of them is about `path`.
pub fn places(path: &Path) -> Vec<PathBuf> {
    let mut places = vec![path.to_path_buf()];
    let mut next = 0;
    // The limit is for links that lead back to themselves.
    while next < places.len() && places.len() < 20 {
        let from = places[next].clone();
        for top in from.ancestors().filter(|dir| is_linked(dir)) {
            let rest = from.strip_prefix(top).unwrap_or(Path::new(""));
            let place = root(top).join(rest).components().collect();
            if !places.contains(&place) {
                places.push(place);
            }
        }
        next += 1;
    }
    places
}

/// Read-only git: no locks taken, no hooks or helpers from the repository run.
pub fn git(dir: &Path, args: &[&str]) -> Option<String> {
    let out = Command::new("git")
        .args(["--no-optional-locks", "-c", "core.fsmonitor=false", "-C"])
        .arg(dir)
        .args(args)
        // Set in the shell, these would answer for every directory.
        .env_remove("GIT_DIR")
        .env_remove("GIT_WORK_TREE")
        .env_remove("GIT_COMMON_DIR")
        .env_remove("GIT_INDEX_FILE")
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
