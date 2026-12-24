use std::fs;
use std::io::{Read, Write};
use std::os::unix::fs::{DirBuilderExt, MetadataExt, PermissionsExt};
use std::os::unix::net::UnixStream as StdUnixStream;
use std::path::{Path, PathBuf};
use std::time::Duration;

use tokio::io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader};
use tokio::net::{UnixListener, UnixStream};
use tokio::time::timeout;

use crate::error::SkydiveError;
use crate::grant::LIMIT_BYTES;

pub const MAX_COMMAND_LINE_BYTES: usize = 128;
pub const IPC_CLIENT_TIMEOUT: Duration = Duration::from_secs(7);
pub const IPC_SERVER_READ_TIMEOUT: Duration = Duration::from_millis(6500);

/// Return the current effective UID via libc.
pub fn current_uid() -> u32 {
    unsafe { libc::geteuid() }
}

/// Resolve and validate `$XDG_RUNTIME_DIR/skydive-$UID/view.sock` with strict mode `0o700`.
pub fn socket_address() -> Result<PathBuf, SkydiveError> {
    let base = std::env::var_os("XDG_RUNTIME_DIR")
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/tmp"));
    socket_address_in(&base)
}

pub fn socket_address_in(base: &Path) -> Result<PathBuf, SkydiveError> {
    let uid = current_uid();
    let dir = base.join(format!("skydive-{uid}"));
    if !dir.exists() {
        fs::DirBuilder::new()
            .mode(0o700)
            .recursive(false)
            .create(&dir)?;
    }
    let meta = fs::symlink_metadata(&dir)?;
    if !meta.file_type().is_dir() || meta.uid() != uid || (meta.permissions().mode() & 0o077) != 0 {
        return Err(SkydiveError::UnsafeRuntimeDir);
    }
    Ok(dir.join("view.sock"))
}

/// Blocking Unix-socket request used by the CLI and MCP stdio server.
pub fn request(op: &str) -> Result<Vec<u8>, SkydiveError> {
    let path = socket_address()?;
    request_at(&path, op)
}

pub fn request_at(path: &Path, op: &str) -> Result<Vec<u8>, SkydiveError> {
    if !op.is_ascii() || op.contains('\n') || op.contains('\r') || op.len() >= MAX_COMMAND_LINE_BYTES
    {
        return Err(SkydiveError::Unavailable("Invalid operation"));
    }
    let mut stream = StdUnixStream::connect(path)?;
    stream.set_read_timeout(Some(IPC_CLIENT_TIMEOUT))?;
    stream.set_write_timeout(Some(IPC_CLIENT_TIMEOUT))?;

    let mut payload = Vec::with_capacity(op.len() + 1);
    payload.extend_from_slice(op.as_bytes());
    payload.push(b'\n');
    stream.write_all(&payload)?;

    let mut data = Vec::new();
    stream
        .take((LIMIT_BYTES + 1) as u64)
        .read_to_end(&mut data)?;

    if data.is_empty() || data.len() > LIMIT_BYTES {
        return Err(SkydiveError::Unavailable("Unavailable"));
    }
    if op == "view" && !data.starts_with(&[0xff, 0xd8]) {
        return Err(SkydiveError::Unavailable("Unavailable"));
    }
    Ok(data)
}

/// Bind a user-only Unix socket (`0o600` inside `0o700` dir) for the Skydive daemon.
pub fn bind_listener(path: &Path) -> Result<UnixListener, SkydiveError> {
    if path.exists() {
        let _ = fs::remove_file(path);
    }
    let listener = UnixListener::bind(path)?;
    fs::set_permissions(path, fs::Permissions::from_mode(0o600))?;
    Ok(listener)
}

/// Read one bounded command line from an incoming Unix client after verifying `SO_PEERCRED`.
///
/// **Bug fixes vs Python `skydive_gui.py`**:
/// 1. Verifies peer UID via kernel `SO_PEERCRED` (`stream.peer_cred()`).
/// 2. Bounds line reads with `AsyncReadExt::take(MAX_COMMAND_LINE_BYTES)` so an attacker/buggy
///    client sending >96 bytes without `\n` is immediately rejected instead of hanging for 6.5s!
pub async fn read_verified_command(stream: &mut UnixStream) -> Result<String, SkydiveError> {
    let cred = stream.peer_cred()?;
    if cred.uid() != current_uid() {
        return Err(SkydiveError::Unavailable("Peer UID mismatch"));
    }

    let mut reader = BufReader::new(stream.take(MAX_COMMAND_LINE_BYTES as u64));
    let mut buf = Vec::with_capacity(64);
    let read_res = timeout(IPC_SERVER_READ_TIMEOUT, reader.read_until(b'\n', &mut buf)).await;
    let n = match read_res {
        Ok(Ok(n)) => n,
        Ok(Err(e)) => return Err(SkydiveError::Io(e)),
        Err(_) => return Err(SkydiveError::Unavailable("Read timeout")),
    };
    if n == 0 || !buf.ends_with(b"\n") {
        return Err(SkydiveError::Unavailable("Malformed or oversized command"));
    }
    buf.pop(); // strip '\n'
    String::from_utf8(buf).map_err(|_| SkydiveError::Unavailable("Non-UTF8 command"))
}

pub async fn write_response(stream: &mut UnixStream, body: &[u8]) -> Result<(), SkydiveError> {
    stream.write_all(body).await?;
    let _ = stream.shutdown().await;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn server_verifies_peer_cred_and_rejects_oversized_line() {
        let tmp = tempfile::tempdir().unwrap();
        let sock = socket_address_in(tmp.path()).unwrap();
        let listener = bind_listener(&sock).unwrap();

        let server = tokio::spawn(async move {
            // 1) Valid request
            let (mut s1, _) = listener.accept().await.unwrap();
            let cmd = read_verified_command(&mut s1).await.unwrap();
            assert_eq!(cmd, "status");
            write_response(&mut s1, b"Sharing is off").await.unwrap();

            // 2) Oversized request without newline -> immediate error, no 6.5s hang
            let (mut s2, _) = listener.accept().await.unwrap();
            let err = read_verified_command(&mut s2).await;
            assert!(err.is_err());
        });

        let sock_clone = sock.clone();
        let resp = tokio::task::spawn_blocking(move || request_at(&sock_clone, "status"))
            .await
            .unwrap()
            .unwrap();
        assert_eq!(resp, b"Sharing is off");

        let mut bad = UnixStream::connect(&sock).await.unwrap();
        bad.write_all(&vec![b'A'; MAX_COMMAND_LINE_BYTES + 10]).await.unwrap();
        let _ = bad.shutdown().await;

        server.await.unwrap();
    }
}
