use std::time::{Duration, Instant};

use crate::engine::{Action, Session, Transport};
use crate::error::{Blocked, SkydiveError};
use crate::imaging::{RgbFrame, downsampled_mean_abs_diff, region_mean_abs_diff};

/// X11 / Wayland keysym table matching `noca_bridge/skydive_control.py`.
pub const KEY_ENTER: u32 = 0xff0d;
pub const KEY_TAB: u32 = 0xff09;
pub const KEY_BACKSPACE: u32 = 0xff08;
pub const KEY_ESCAPE: u32 = 0xff1b;
pub const KEY_DOWN: u32 = 0xff54;
pub const KEY_UP: u32 = 0xff52;

pub const MAX_COMMAND_LEN: usize = 69;
pub const MAX_TYPE_LEN: usize = 64;
const CONTROL_REFERENCE_TTL: Duration = Duration::from_secs(45);

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ParsedCommand {
    Click { x: u32, y: u32 },
    Move { x: u32, y: u32 },
    Type(String),
    Press(u32),
}

pub fn is_supported_keysym(code: u32) -> bool {
    matches!(
        code,
        KEY_ENTER | KEY_TAB | KEY_BACKSPACE | KEY_ESCAPE | KEY_DOWN | KEY_UP
    )
}

/// Strict zero-regex command parser matching `skydive_control.parse`.
///
/// Grammar:
/// - `click X Y` or `move X Y` where X, Y are 1..=4 ASCII digits
/// - `type TEXT` where TEXT is 1..=64 chars in `[a-z0-9 .@/_-]`
/// - `enter | tab | backspace | escape | up | down`
pub fn parse_command(command: &str) -> Result<ParsedCommand, SkydiveError> {
    if command.is_empty() || command.len() > MAX_COMMAND_LEN {
        return Err(SkydiveError::InvalidAction(usage_msg().to_string()));
    }
    if command.contains('\n') || command.contains('\r') {
        return Err(SkydiveError::InvalidAction(usage_msg().to_string()));
    }

    match command {
        "enter" => return Ok(ParsedCommand::Press(KEY_ENTER)),
        "tab" => return Ok(ParsedCommand::Press(KEY_TAB)),
        "backspace" => return Ok(ParsedCommand::Press(KEY_BACKSPACE)),
        "escape" => return Ok(ParsedCommand::Press(KEY_ESCAPE)),
        "up" => return Ok(ParsedCommand::Press(KEY_UP)),
        "down" => return Ok(ParsedCommand::Press(KEY_DOWN)),
        _ => {}
    }

    if let Some(rest) = command.strip_prefix("type ") {
        if rest.is_empty() || rest.len() > MAX_TYPE_LEN {
            return Err(SkydiveError::InvalidAction(usage_msg().to_string()));
        }
        if rest.bytes().all(is_allowed_type_byte) {
            return Ok(ParsedCommand::Type(rest.to_string()));
        }
        return Err(SkydiveError::InvalidAction(usage_msg().to_string()));
    }

    let (is_click, rest) = if let Some(r) = command.strip_prefix("click ") {
        (true, r)
    } else if let Some(r) = command.strip_prefix("move ") {
        (false, r)
    } else {
        return Err(SkydiveError::InvalidAction(usage_msg().to_string()));
    };

    let mut parts = rest.split(' ');
    let x_str = parts
        .next()
        .ok_or_else(|| SkydiveError::InvalidAction(usage_msg().to_string()))?;
    let y_str = parts
        .next()
        .ok_or_else(|| SkydiveError::InvalidAction(usage_msg().to_string()))?;
    if parts.next().is_some() {
        return Err(SkydiveError::InvalidAction(usage_msg().to_string()));
    }

    let x = parse_coord(x_str)?;
    let y = parse_coord(y_str)?;
    if is_click {
        Ok(ParsedCommand::Click { x, y })
    } else {
        Ok(ParsedCommand::Move { x, y })
    }
}

fn is_allowed_type_byte(b: u8) -> bool {
    matches!(b, b'a'..=b'z' | b'0'..=b'9' | b' ' | b'.' | b'@' | b'/' | b'_' | b'-')
}

fn parse_coord(s: &str) -> Result<u32, SkydiveError> {
    if s.is_empty() || s.len() > 4 || !s.bytes().all(|b| b.is_ascii_digit()) {
        return Err(SkydiveError::InvalidAction(usage_msg().to_string()));
    }
    s.parse::<u32>()
        .map_err(|_| SkydiveError::InvalidAction(usage_msg().to_string()))
}

const fn usage_msg() -> &'static str {
    "Use click X Y, move X Y, type TEXT, enter, tab, backspace, escape, up or down."
}

/// Single-step desktop input controller with zero-copy reference verification.
pub struct Control {
    reference: Option<RgbFrame>,
    shared_size: (u32, u32),
    deadline: Option<Instant>,
}

impl Default for Control {
    fn default() -> Self {
        Self::new()
    }
}

impl Control {
    pub fn new() -> Self {
        Self {
            reference: None,
            shared_size: (0, 0),
            deadline: None,
        }
    }

    pub fn remember(&mut self, image: RgbFrame, shared_size: (u32, u32)) {
        self.reference = Some(image);
        self.shared_size = shared_size;
        self.deadline = Some(Instant::now() + CONTROL_REFERENCE_TTL);
    }

    pub fn clear(&mut self) {
        self.reference = None;
        self.deadline = None;
    }

    /// Consume the single-use reference frame, capture a fresh frame, verify no unexpected
    /// screen/target drift using zero-copy SIMD-friendly diffs, and dispatch one action.
    pub fn apply<T, F>(
        &mut self,
        session: &mut Session<T>,
        command: &str,
        mut checkpoint: F,
    ) -> Result<(), SkydiveError>
    where
        T: Transport,
        F: FnMut() -> Result<(), Blocked>,
    {
        let previous = self.reference.take();
        let deadline = self.deadline;

        let Some(previous) = previous else {
            return Err(Blocked("Read a fresh frame before acting.").into());
        };
        if deadline.is_none_or(|d| Instant::now() >= d) {
            return Err(Blocked("Read a fresh frame before acting.").into());
        }

        let parsed = parse_command(command)?;
        let (seen, current) = session.observe()?;
        checkpoint()?;

        if current.dimensions() != previous.dimensions()
            || deadline.is_none_or(|d| Instant::now() >= d)
        {
            return Err(Blocked("Display changed or frame expired.").into());
        }

        let action = match parsed {
            ParsedCommand::Click { x, y } | ParsedCommand::Move { x, y } => {
                let (w, h) = self.shared_size;
                if w == 0 || h == 0 || x >= w || y >= h {
                    return Err(Blocked("Target outside the shared image.").into());
                }
                let mapped_x = (((x as f64) + 0.5) * (current.width as f64) / (w as f64)) as u32;
                let mapped_y = (((y as f64) + 0.5) * (current.height as f64) / (h as f64)) as u32;

                let x0 = mapped_x.saturating_sub(65);
                let y0 = mapped_y.saturating_sub(25);
                let x1 = (mapped_x + 65).min(current.width);
                let y1 = (mapped_y + 25).min(current.height);

                let delta = region_mean_abs_diff(&previous, &current, x0, y0, x1, y1);
                if delta > 15.0 {
                    return Err(Blocked("Click target changed. Read the screen again.").into());
                }

                if matches!(parsed, ParsedCommand::Click { .. }) {
                    Action::Click(mapped_x, mapped_y)
                } else {
                    Action::Hover(mapped_x, mapped_y)
                }
            }
            ParsedCommand::Type(text) => {
                let delta = downsampled_mean_abs_diff(&previous, &current, 160, 90);
                if delta > 5.0 {
                    return Err(Blocked("Screen changed. Read it again before typing.").into());
                }
                Action::Type(text)
            }
            ParsedCommand::Press(code) => {
                let delta = downsampled_mean_abs_diff(&previous, &current, 160, 90);
                if delta > 5.0 {
                    return Err(Blocked("Screen changed. Read it again before typing.").into());
                }
                Action::Press(code)
            }
        };

        session.dispatch(&seen, action, checkpoint)?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_valid_commands() {
        assert_eq!(
            parse_command("click 554 364").unwrap(),
            ParsedCommand::Click { x: 554, y: 364 }
        );
        assert_eq!(
            parse_command("move 0 1079").unwrap(),
            ParsedCommand::Move { x: 0, y: 1079 }
        );
        assert_eq!(
            parse_command("type hello user@example.com/a_b-1").unwrap(),
            ParsedCommand::Type("hello user@example.com/a_b-1".into())
        );
        assert_eq!(parse_command("enter").unwrap(), ParsedCommand::Press(KEY_ENTER));
        assert_eq!(parse_command("escape").unwrap(), ParsedCommand::Press(KEY_ESCAPE));
    }

    #[test]
    fn reject_invalid_commands() {
        let bad = [
            "click -1 2",
            "enter\ntab",
            "type a\nb",
            &format!("type {}", "a".repeat(65)),
            "type UPPER",
            "ctrl",
            "",
            "click 10000 1",
            "click 1 2 3",
            "type ",
        ];
        for cmd in bad {
            assert!(parse_command(cmd).is_err(), "expected error for {cmd:?}");
        }
    }
}
