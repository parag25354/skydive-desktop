use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use crate::error::SkydiveError;

pub const LIMIT_BYTES: usize = 2_000_000;
pub const OFF_STATUS: &str = "Sharing is off. Open skydive and approve a screen or image.";
pub const DURATIONS: [u32; 8] = [5, 10, 15, 30, 60, 120, 240, 0];

pub fn format_duration(minutes: u32) -> Result<String, SkydiveError> {
    if !DURATIONS.contains(&minutes) {
        return Err(SkydiveError::UnsupportedDuration(minutes as i64));
    }
    if minutes == 0 {
        return Ok("Unlimited".to_string());
    }
    if minutes % 60 == 0 {
        return Ok(format!("{} h", minutes / 60));
    }
    Ok(format!("{minutes} min"))
}

#[derive(Debug, Clone)]
enum Expiry {
    Inactive,
    Until(Instant),
    Unlimited,
}

#[derive(Debug, Clone)]
struct GrantInner {
    control: bool,
    image: Option<Vec<u8>>,
    expiry: Expiry,
    total_seconds: Option<f64>,
}

impl Default for GrantInner {
    fn default() -> Self {
        Self {
            control: false,
            image: None,
            expiry: Expiry::Inactive,
            total_seconds: None,
        }
    }
}

/// Thread-safe consent grant manager.
///
/// Unlike the Python version (which had unsynchronized cross-thread access to `until`,
/// `command`, and `control`), every state transition is protected by a Mutex.
#[derive(Debug, Clone, Default)]
pub struct Grant {
    inner: Arc<Mutex<GrantInner>>,
}

impl Grant {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn clear(&self) {
        let mut g = self.inner.lock().unwrap();
        *g = GrantInner::default();
    }

    pub fn allow(
        &self,
        image: Option<Vec<u8>>,
        control: bool,
        minutes: u32,
    ) -> Result<(), SkydiveError> {
        self.allow_at(image, control, minutes, Instant::now())
    }

    pub fn allow_at(
        &self,
        image: Option<Vec<u8>>,
        control: bool,
        minutes: u32,
        now: Instant,
    ) -> Result<(), SkydiveError> {
        format_duration(minutes)?;
        let mut g = self.inner.lock().unwrap();
        let has_image = image.is_some();
        g.control = control && !has_image;
        g.image = image;
        if has_image {
            g.total_seconds = Some(120.0);
            g.expiry = Expiry::Until(now + Duration::from_secs(120));
        } else if minutes == 0 {
            g.total_seconds = None;
            g.expiry = Expiry::Unlimited;
        } else {
            let secs = (minutes as u64) * 60;
            g.total_seconds = Some(secs as f64);
            g.expiry = Expiry::Until(now + Duration::from_secs(secs));
        }
        Ok(())
    }

    pub fn is_control(&self) -> bool {
        self.is_control_at(Instant::now())
    }

    pub fn is_control_at(&self, now: Instant) -> bool {
        let g = self.inner.lock().unwrap();
        g.control && Self::remaining_inner(&g, now).is_some()
    }

    pub fn remaining(&self) -> Option<Duration> {
        self.remaining_at(Instant::now())
    }

    /// Returns `Some(Duration::MAX)` for Unlimited, `Some(rem)` for active timed grants,
    /// or `None` when inactive/expired.
    pub fn remaining_at(&self, now: Instant) -> Option<Duration> {
        let g = self.inner.lock().unwrap();
        Self::remaining_inner(&g, now)
    }

    fn remaining_inner(g: &GrantInner, now: Instant) -> Option<Duration> {
        match g.expiry {
            Expiry::Inactive => None,
            Expiry::Unlimited => Some(Duration::MAX),
            Expiry::Until(deadline) => deadline.checked_duration_since(now).filter(|d| !d.is_zero()),
        }
    }

    pub fn status(&self) -> String {
        self.status_at(Instant::now())
    }

    pub fn status_at(&self, now: Instant) -> String {
        let g = self.inner.lock().unwrap();
        let Some(rem) = Self::remaining_inner(&g, now) else {
            return OFF_STATUS.to_string();
        };
        let mode = if g.image.is_some() {
            "One image"
        } else if g.control {
            "Control"
        } else {
            "Live"
        };
        if rem == Duration::MAX {
            return format!("{mode} · Unlimited");
        }
        let left_secs = rem.as_secs_f64().ceil() as u64;
        format!("{mode} · {:02}:{:02} left", left_secs / 60, left_secs % 60)
    }

    /// Atomically consume a one-shot image grant or invoke `capture` for a live grant,
    /// re-checking expiry after capture so expired frames are never returned.
    pub fn take<F>(&self, capture: F) -> Option<Vec<u8>>
    where
        F: FnOnce() -> Option<Vec<u8>>,
    {
        self.take_at(capture, Instant::now)
    }

    pub fn take_at<F, C>(&self, capture: F, clock: C) -> Option<Vec<u8>>
    where
        F: FnOnce() -> Option<Vec<u8>>,
        C: Fn() -> Instant,
    {
        {
            let mut g = self.inner.lock().unwrap();
            if Self::remaining_inner(&g, clock()).is_none() {
                *g = GrantInner::default();
                return None;
            }
            if let Some(img) = g.image.take() {
                *g = GrantInner::default();
                return Some(img);
            }
        }
        let data = capture()?;
        let mut g = self.inner.lock().unwrap();
        if Self::remaining_inner(&g, clock()).is_some() {
            Some(data)
        } else {
            *g = GrantInner::default();
            None
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::Cell;

    #[test]
    fn single_image_consumed_once_and_never_inherits_control() {
        let grant = Grant::new();
        assert!(grant.take(|| Some(b"nope".to_vec())).is_none());

        grant.allow(Some(b"preview".to_vec()), true, 5).unwrap();
        assert!(!grant.is_control());
        assert_eq!(grant.take(|| unreachable!()), Some(b"preview".to_vec()));
        assert!(grant.take(|| unreachable!()).is_none());
    }

    #[test]
    fn timeout_during_capture_drops_late_frame() {
        let grant = Grant::new();
        let t0 = Instant::now();
        let now = Cell::new(t0);
        grant.allow_at(None, false, 5, t0).unwrap();

        let out = grant.take_at(
            || {
                now.set(t0 + Duration::from_secs(301));
                Some(b"late".to_vec())
            },
            || now.get(),
        );
        assert!(out.is_none());
        assert!(grant.remaining_at(now.get()).is_none());
    }

    #[test]
    fn durations_and_unlimited_status() {
        let grant = Grant::new();
        let t0 = Instant::now();
        for &m in &DURATIONS {
            grant.allow_at(None, true, m, t0).unwrap();
            if m == 0 {
                assert_eq!(grant.status_at(t0), "Control · Unlimited");
            } else {
                assert!(grant.remaining_at(t0).is_some());
                assert!(grant.remaining_at(t0 + Duration::from_secs(m as u64 * 60)).is_none());
            }
        }
        for bad in [1, 7, 13, 999] {
            assert!(grant.allow(None, false, bad).is_err());
        }
    }
}
