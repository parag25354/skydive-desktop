"""PipeWire via the restricted descriptor returned by ScreenCast."""
import os
import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstApp", "1.0")
gi.require_version("GstVideo", "1.0")
from gi.repository import Gst, GstApp, GstVideo
from PIL import Image
from .engine import Blocked


def plugins():
    Gst.init(None)
    return all(Gst.ElementFactory.find(n) for n in
               ("pipewiresrc", "videoconvert", "appsink"))


class Video:
    def __init__(self, fd, display):
        self.fd = fd
        self.pipeline = None
        self._last_frame = None
        try:
            if not plugins():
                raise Blocked("Install PipeWire and GStreamer plug-ins.")
            self.pipeline = Gst.parse_launch(
                "pipewiresrc name=source always-copy=false ! videoconvert ! "
                "video/x-raw,format=RGB ! appsink name=frames sync=false max-buffers=1 drop=true")
            source = self.pipeline.get_by_name("source")
            source.set_property("fd", fd)
            if display.serial and source.find_property("target-object"):
                source.set_property("target-object", str(display.serial))
            else:
                source.set_property("path", str(display.node))
            self.sink = self.pipeline.get_by_name("frames")
            self.bus = self.pipeline.get_bus()
            if self.pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
                raise Blocked("PipeWire could not open the shared monitor.")
        except Exception:
            self.close()
            raise

    def healthy(self):
        return self.pipeline is not None and not self.bus.pop_filtered(
            Gst.MessageType.ERROR | Gst.MessageType.EOS)

    def read(self):
        # Drain queued buffers to the newest sample without discarding the last valid frame
        # on an idle Wayland desktop (PipeWire ScreenCast only pushes frames on damage).
        sample = None
        while True:
            newer = self.sink.try_pull_sample(0)
            if newer is None:
                break
            sample = newer
        if sample is None:
            last = getattr(self, "_last_frame", None)
            wait_ms = 40 if last is not None else 850
            sample = self.sink.try_pull_sample(wait_ms * Gst.MSECOND)
            if sample is None:
                if last is not None and self.healthy():
                    return last.copy()
                raise TimeoutError
        buffer = sample.get_buffer()
        caps = sample.get_caps()
        info = GstVideo.VideoInfo.new_from_caps(caps)
        if buffer.has_flags(Gst.BufferFlags.CORRUPTED | Gst.BufferFlags.GAP):
            raise Blocked("Invalid frame. Reconnect.")
        if any(sample.get_caps().get_structure(0).has_field(k)
               for k in ("crop", "orientation")):
            raise Blocked("Unsupported stream crop or orientation.")
        if buffer.get_meta(GstVideo.video_crop_meta_api_get_type()) or (
            buffer.get_meta(GstVideo.video_affine_transformation_meta_api_get_type())
        ):
            raise Blocked("Compositor transform needs verification.")
        meta = GstVideo.buffer_get_video_meta(buffer)
        stride = meta.stride[0] if meta else info.stride[0]
        offset = meta.offset[0] if meta else info.offset[0]
        if not (0 < info.width * info.height <= 33554432 and
                info.width * 3 <= stride and offset + stride * info.height <= buffer.get_size()):
            raise Blocked("Invalid stream dimensions.")
        frame = Image.frombytes("RGB", (info.width, info.height),
                                buffer.extract_dup(offset, stride * info.height), "raw", "RGB", stride)
        self._last_frame = frame
        return frame

    def close(self):
        self._last_frame = None
        if self.pipeline:
            self.pipeline.set_state(Gst.State.NULL)
            self.pipeline = None
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1
