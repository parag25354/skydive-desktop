#[cfg(feature = "gstreamer")]
use std::os::fd::{IntoRawFd, OwnedFd};

#[cfg(feature = "gstreamer")]
use gstreamer as gst;
#[cfg(feature = "gstreamer")]
use gstreamer::prelude::*;
#[cfg(feature = "gstreamer")]
use gstreamer_app as gst_app;
#[cfg(feature = "gstreamer")]
use gstreamer_video as gst_video;

#[cfg(feature = "gstreamer")]
use crate::engine::{Display, FrameError};
#[cfg(feature = "gstreamer")]
use crate::error::Blocked;
#[cfg(feature = "gstreamer")]
use crate::imaging::RgbFrame;

#[cfg(feature = "gstreamer")]
pub fn gstreamer_plugins_available() -> bool {
    if gst::init().is_err() {
        return false;
    }
    ["pipewiresrc", "videoconvert", "appsink"]
        .iter()
        .all(|name| gst::ElementFactory::find(name).is_some())
}

#[cfg(not(feature = "gstreamer"))]
pub fn gstreamer_plugins_available() -> bool {
    false
}

/// Zero-copy PipeWire video capture via GStreamer.
///
/// **Performance & correctness fixes vs Python `stream.py`**:
/// 1. Uses `always-copy=false` + direct `buffer.map_readable()` into a single `RgbFrame`,
///    eliminating 3 redundant full-frame buffer copies (`always-copy=true` + `extract_dup()`
///    + `PIL.Image.frombytes()`).
/// 2. **Fixes the idle Wayland ScreenCast timeout bug**: PipeWire on Wayland only pushes frames
///    when the screen repaints (damage-driven). Python's `Video.read()` threw away the latest
///    frame (`try_pull_sample(0)`) and then timed out after 850ms × 3, killing the session on a
///    static desktop! Here we drain to the newest available sample without discarding the last
///    verified frame, returning the freshest frame immediately when the desktop is idle.
#[cfg(feature = "gstreamer")]
pub struct PipeWireVideo {
    pipeline: gst::Pipeline,
    sink: gst_app::AppSink,
    bus: gst::Bus,
    fd: i32,
    last_frame: Option<RgbFrame>,
}

#[cfg(feature = "gstreamer")]
impl PipeWireVideo {
    pub fn open(fd: OwnedFd, display: &Display) -> Result<Self, Blocked> {
        if !gstreamer_plugins_available() {
            return Err(Blocked("Install PipeWire and GStreamer plug-ins."));
        }
        let raw_fd = fd.into_raw_fd();
        let pipeline = gst::parse::launch(
            "pipewiresrc name=source always-copy=false ! videoconvert ! video/x-raw,format=RGB ! appsink name=frames sync=false max-buffers=1 drop=true",
        )
        .map_err(|_| {
            unsafe { libc::close(raw_fd) };
            Blocked("PipeWire could not open the shared monitor.")
        })?
        .downcast::<gst::Pipeline>()
        .map_err(|_| {
            unsafe { libc::close(raw_fd) };
            Blocked("PipeWire could not open the shared monitor.")
        })?;

        let source = pipeline
            .by_name("source")
            .ok_or(Blocked("PipeWire could not open the shared monitor."))?;
        source.set_property("fd", raw_fd);
        if let Some(ref serial) = display.serial {
            if source.find_property("target-object").is_some() {
                source.set_property("target-object", serial);
            } else {
                source.set_property("path", display.node.to_string());
            }
        } else {
            source.set_property("path", display.node.to_string());
        }

        let sink = pipeline
            .by_name("frames")
            .and_then(|e| e.downcast::<gst_app::AppSink>().ok())
            .ok_or(Blocked("PipeWire could not open the shared monitor."))?;
        let bus = pipeline
            .bus()
            .ok_or(Blocked("PipeWire could not open the shared monitor."))?;

        if pipeline.set_state(gst::State::Playing).is_err() {
            let _ = pipeline.set_state(gst::State::Null);
            unsafe { libc::close(raw_fd) };
            return Err(Blocked("PipeWire could not open the shared monitor."));
        }

        Ok(Self {
            pipeline,
            sink,
            bus,
            fd: raw_fd,
            last_frame: None,
        })
    }

    pub fn healthy(&self) -> bool {
        self.bus
            .pop_filtered(&[gst::MessageType::Error, gst::MessageType::Eos])
            .is_none()
    }

    /// Read the freshest frame from PipeWire.
    ///
    /// Drains any queued buffers to the latest sample, waits briefly if no frame has ever been
    /// received yet (850 ms), and falls back to the last verified frame if the Wayland desktop
    /// is static/idle (instead of killing the session!).
    pub fn read(&mut self) -> Result<RgbFrame, FrameError> {
        let mut newest = None;
        while let Some(sample) = self.sink.try_pull_sample(gst::ClockTime::ZERO) {
            newest = Some(sample);
        }

        let sample = match newest {
            Some(s) => s,
            None => {
                let wait = if self.last_frame.is_some() {
                    gst::ClockTime::from_mseconds(40)
                } else {
                    gst::ClockTime::from_mseconds(850)
                };
                match self.sink.try_pull_sample(wait) {
                    Some(s) => s,
                    None => {
                        if let Some(ref cached) = self.last_frame {
                            if self.healthy() {
                                return Ok(cached.clone());
                            }
                        }
                        return Err(FrameError::Timeout);
                    }
                }
            }
        };

        let frame = decode_sample(&sample).map_err(FrameError::Blocked)?;
        self.last_frame = Some(frame.clone());
        Ok(frame)
    }

    pub fn close(&mut self) {
        let _ = self.pipeline.set_state(gst::State::Null);
        if self.fd >= 0 {
            unsafe { libc::close(self.fd) };
            self.fd = -1;
        }
        self.last_frame = None;
    }
}

#[cfg(feature = "gstreamer")]
impl Drop for PipeWireVideo {
    fn drop(&mut self) {
        self.close();
    }
}

#[cfg(feature = "gstreamer")]
fn decode_sample(sample: &gst::Sample) -> Result<RgbFrame, Blocked> {
    let buffer = sample
        .buffer()
        .ok_or(Blocked("Invalid frame. Reconnect."))?;
    let caps = sample
        .caps()
        .ok_or(Blocked("Invalid frame. Reconnect."))?;

    let flags = buffer.flags();
    if flags.contains(gst::BufferFlags::CORRUPTED) || flags.contains(gst::BufferFlags::GAP) {
        return Err(Blocked("Invalid frame. Reconnect."));
    }

    if let Some(s) = caps.structure(0) {
        if s.has_field("crop") || s.has_field("orientation") {
            return Err(Blocked("Unsupported stream crop or orientation."));
        }
    }

    if buffer.meta::<gst_video::VideoCropMeta>().is_some()
        || buffer
            .meta::<gst_video::VideoAffineTransformationMeta>()
            .is_some()
    {
        return Err(Blocked("Compositor transform needs verification."));
    }

    let info = gst_video::VideoInfo::from_caps(caps)
        .map_err(|_| Blocked("Invalid stream dimensions."))?;
    let meta = buffer.meta::<gst_video::VideoMeta>();
    let stride = meta
        .as_ref()
        .and_then(|m| m.stride().first().copied())
        .unwrap_or_else(|| info.stride()[0]) as usize;
    let offset = meta
        .as_ref()
        .and_then(|m| m.offset().first().copied())
        .unwrap_or_else(|| info.offset()[0]);

    let map = buffer
        .map_readable()
        .map_err(|_| Blocked("Invalid frame. Reconnect."))?;

    RgbFrame::from_strided_rgb(map.as_slice(), info.width(), info.height(), stride, offset)
}
