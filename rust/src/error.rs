use thiserror::Error;

/// Fixed, non-personal error type matching Skydive's security model.
/// Only static or sanitized diagnostic messages may cross IPC or reach the UI.
#[derive(Debug, Error, Clone, PartialEq, Eq)]
#[error("{0}")]
pub struct Blocked(pub &'static str);

impl Blocked {
    pub const fn new(msg: &'static str) -> Self {
        Self(msg)
    }
}

#[derive(Debug, Error)]
pub enum SkydiveError {
    #[error("{0}")]
    Blocked(#[from] Blocked),

    #[error("Invalid desktop action: {0}")]
    InvalidAction(String),

    #[error("Unsupported duration: {0}")]
    UnsupportedDuration(i64),

    #[error("I/O error: {0}")]
    Io(#[from] std::io::Error),

    #[error("Unsafe runtime directory")]
    UnsafeRuntimeDir,

    #[error("IPC unavailable: {0}")]
    Unavailable(&'static str),

    #[error("D-Bus error: {0}")]
    Dbus(String),

    #[error("JSON error: {0}")]
    Json(#[from] serde_json::Error),
}
