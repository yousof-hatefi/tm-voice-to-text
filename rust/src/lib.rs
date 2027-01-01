//! Shared helpers and the Shenava inference core (a port of app/shenava-core.js).
pub mod core;

use std::path::PathBuf;

/// Project root: the first directory above the executable (or the current
/// directory) that contains `app/index.html`. `TMVOICE_ROOT` overrides it.
pub fn find_root() -> Option<PathBuf> {
    if let Some(p) = std::env::var_os("TMVOICE_ROOT") {
        return Some(PathBuf::from(p));
    }
    let exe = std::env::current_exe().ok();
    let cwd = std::env::current_dir().ok();
    exe.iter()
        .chain(cwd.iter())
        .flat_map(|p| p.ancestors())
        .find(|d| d.join("app").join("index.html").is_file())
        .map(PathBuf::from)
}
