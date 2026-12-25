use jpeg_encoder::{ColorType, Encoder};

use crate::error::Blocked;
use crate::grant::LIMIT_BYTES;

/// Maximum pixel count allowed (matches Python `stream.py`: 33,554,432 = 8K UHD).
pub const MAX_PIXELS: usize = 33_554_432;

/// Contiguous RGB24 image frame stored as tightly-packed `[R, G, B, ...]`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RgbFrame {
    pub width: u32,
    pub height: u32,
    pub data: Vec<u8>,
}

impl RgbFrame {
    pub fn new(width: u32, height: u32, data: Vec<u8>) -> Result<Self, Blocked> {
        let pixels = (width as usize).saturating_mul(height as usize);
        if pixels == 0 || pixels > MAX_PIXELS || data.len() != pixels.saturating_mul(3) {
            return Err(Blocked("Invalid stream dimensions."));
        }
        Ok(Self {
            width,
            height,
            data,
        })
    }

    /// Copy from a potentially padded-stride source buffer in a single pass.
    pub fn from_strided_rgb(
        src: &[u8],
        width: u32,
        height: u32,
        stride: usize,
        offset: usize,
    ) -> Result<Self, Blocked> {
        let w = width as usize;
        let h = height as usize;
        let pixels = w.saturating_mul(h);
        let row_bytes = w.saturating_mul(3);
        if pixels == 0
            || pixels > MAX_PIXELS
            || stride < row_bytes
            || offset.saturating_add(stride.saturating_mul(h)) > src.len()
        {
            return Err(Blocked("Invalid stream dimensions."));
        }

        if stride == row_bytes {
            let end = offset + row_bytes * h;
            return Ok(Self {
                width,
                height,
                data: src[offset..end].to_vec(),
            });
        }

        let mut data = Vec::with_capacity(row_bytes * h);
        for y in 0..h {
            let start = offset + y * stride;
            data.extend_from_slice(&src[start..start + row_bytes]);
        }
        Ok(Self {
            width,
            height,
            data,
        })
    }

    pub fn solid(width: u32, height: u32, rgb: [u8; 3]) -> Self {
        let pixels = (width as usize) * (height as usize);
        let mut data = Vec::with_capacity(pixels * 3);
        for _ in 0..pixels {
            data.extend_from_slice(&rgb);
        }
        Self {
            width,
            height,
            data,
        }
    }

    #[inline]
    pub fn dimensions(&self) -> (u32, u32) {
        (self.width, self.height)
    }
}

/// Zero-copy region-of-interest mean absolute channel difference.
///
/// Computes `max(mean(|dR|), mean(|dG|), mean(|dB|))` over `[x0..x1, y0..y1]` without
/// allocating any cropped copies (eliminates Python's `previous.crop` + `ImageChops.difference`
/// + `ImageStat.Stat`).
pub fn region_mean_abs_diff(
    a: &RgbFrame,
    b: &RgbFrame,
    x0: u32,
    y0: u32,
    x1: u32,
    y1: u32,
) -> f64 {
    if a.dimensions() != b.dimensions() || x0 >= x1 || y0 >= y1 {
        return f64::INFINITY;
    }
    let x1 = x1.min(a.width);
    let y1 = y1.min(a.height);
    if x0 >= x1 || y0 >= y1 {
        return 0.0;
    }

    let stride = (a.width as usize) * 3;
    let x0_b = (x0 as usize) * 3;
    let x1_b = (x1 as usize) * 3;
    let count = ((x1 - x0) as u64) * ((y1 - y0) as u64);

    let mut sum_r: u64 = 0;
    let mut sum_g: u64 = 0;
    let mut sum_b: u64 = 0;

    for y in (y0 as usize)..(y1 as usize) {
        let row_start = y * stride;
        let row_a = &a.data[row_start + x0_b..row_start + x1_b];
        let row_b = &b.data[row_start + x0_b..row_start + x1_b];
        for (pa, pb) in row_a.chunks_exact(3).zip(row_b.chunks_exact(3)) {
            sum_r += pa[0].abs_diff(pb[0]) as u64;
            sum_g += pa[1].abs_diff(pb[1]) as u64;
            sum_b += pa[2].abs_diff(pb[2]) as u64;
        }
    }

    let denom = count as f64;
    (sum_r.max(sum_g).max(sum_b) as f64) / denom
}

/// Zero-allocation box-downsampled full-frame mean absolute channel difference.
///
/// Equivalent to Pillow's `previous.resize((dst_w, dst_h))` + `ImageChops.difference` + `max(mean)`,
/// computed in a single strided pass without allocating intermediate resized images.
pub fn downsampled_mean_abs_diff(a: &RgbFrame, b: &RgbFrame, dst_w: u32, dst_h: u32) -> f64 {
    if a.dimensions() != b.dimensions() || dst_w == 0 || dst_h == 0 {
        return f64::INFINITY;
    }
    let src_w = a.width as usize;
    let src_h = a.height as usize;
    let dw = dst_w as usize;
    let dh = dst_h as usize;

    let mut total_r: f64 = 0.0;
    let mut total_g: f64 = 0.0;
    let mut total_b: f64 = 0.0;

    for ty in 0..dh {
        let y0 = (ty * src_h) / dh;
        let y1 = (((ty + 1) * src_h) / dh).max(y0 + 1).min(src_h);
        for tx in 0..dw {
            let x0 = (tx * src_w) / dw;
            let x1 = (((tx + 1) * src_w) / dw).max(x0 + 1).min(src_w);

            let mut ar: u64 = 0;
            let mut ag: u64 = 0;
            let mut ab: u64 = 0;
            let mut br: u64 = 0;
            let mut bg: u64 = 0;
            let mut bb: u64 = 0;
            let mut n: u64 = 0;

            for y in y0..y1 {
                let row = y * src_w * 3;
                let slice_a = &a.data[row + x0 * 3..row + x1 * 3];
                let slice_b = &b.data[row + x0 * 3..row + x1 * 3];
                for (pa, pb) in slice_a.chunks_exact(3).zip(slice_b.chunks_exact(3)) {
                    ar += pa[0] as u64;
                    ag += pa[1] as u64;
                    ab += pa[2] as u64;
                    br += pb[0] as u64;
                    bg += pb[1] as u64;
                    bb += pb[2] as u64;
                    n += 1;
                }
            }
            if n > 0 {
                let nf = n as f64;
                total_r += ((ar as f64) - (br as f64)).abs() / nf;
                total_g += ((ag as f64) - (bg as f64)).abs() / nf;
                total_b += ((ab as f64) - (bb as f64)).abs() / nf;
            }
        }
    }

    let cells = (dw * dh) as f64;
    (total_r.max(total_g).max(total_b)) / cells
}

/// Fast bilinear resize fitting within `(max_w, max_h)` while preserving aspect ratio.
/// Never upscales.
pub fn resize_fit(frame: &RgbFrame, max_w: u32, max_h: u32) -> RgbFrame {
    if frame.width <= max_w && frame.height <= max_h {
        return frame.clone();
    }
    let scale_w = (max_w as f64) / (frame.width as f64);
    let scale_h = (max_h as f64) / (frame.height as f64);
    let scale = scale_w.min(scale_h);
    let out_w = ((frame.width as f64) * scale).round().max(1.0) as u32;
    let out_h = ((frame.height as f64) * scale).round().max(1.0) as u32;
    resize_bilinear(frame, out_w, out_h)
}

pub fn resize_bilinear(frame: &RgbFrame, out_w: u32, out_h: u32) -> RgbFrame {
    let sw = frame.width as usize;
    let sh = frame.height as usize;
    let dw = out_w as usize;
    let dh = out_h as usize;

    let mut out = vec![0u8; dw * dh * 3];
    let x_ratio = (sw as f64) / (dw as f64);
    let y_ratio = (sh as f64) / (dh as f64);

    // Precompute X interpolation indices & weights once (16-bit fixed-point)
    let mut x_map = Vec::with_capacity(dw);
    for dx in 0..dw {
        let sx_f = ((dx as f64) + 0.5) * x_ratio - 0.5;
        let sx_c = sx_f.clamp(0.0, (sw - 1) as f64);
        let x0 = sx_c.floor() as usize;
        let x1 = (x0 + 1).min(sw - 1);
        let fx = ((sx_c - (x0 as f64)) * 256.0).round() as u32;
        x_map.push((x0 * 3, x1 * 3, fx, 256 - fx));
    }

    let src_stride = sw * 3;
    for dy in 0..dh {
        let sy_f = ((dy as f64) + 0.5) * y_ratio - 0.5;
        let sy_c = sy_f.clamp(0.0, (sh - 1) as f64);
        let y0 = sy_c.floor() as usize;
        let y1 = (y0 + 1).min(sh - 1);
        let fy = ((sy_c - (y0 as f64)) * 256.0).round() as u32;
        let iy = 256 - fy;

        let row0 = &frame.data[y0 * src_stride..(y0 + 1) * src_stride];
        let row1 = &frame.data[y1 * src_stride..(y1 + 1) * src_stride];
        let dst_row = &mut out[dy * dw * 3..(dy + 1) * dw * 3];

        for (dx, &(x0, x1, fx, ix)) in x_map.iter().enumerate() {
            let d = dx * 3;
            for c in 0..3 {
                let top = (row0[x0 + c] as u32) * ix + (row0[x1 + c] as u32) * fx;
                let bot = (row1[x0 + c] as u32) * ix + (row1[x1 + c] as u32) * fx;
                dst_row[d + c] = ((top * iy + bot * fy + 32768) >> 16) as u8;
            }
        }
    }

    RgbFrame {
        width: out_w,
        height: out_h,
        data: out,
    }
}

/// Encode an `RgbFrame` as JPEG (max 1920x1440, quality 88, <= 2MB), matching `skydive_gui.jpeg()`.
pub fn encode_jpeg(frame: &RgbFrame, quality: u8) -> Result<Vec<u8>, Blocked> {
    let fitted = if frame.width > 1920 || frame.height > 1440 {
        resize_fit(frame, 1920, 1440)
    } else {
        frame.clone()
    };
    let mut out = Vec::with_capacity(128 * 1024);
    let encoder = Encoder::new(&mut out, quality);
    encoder
        .encode(&fitted.data, fitted.width as u16, fitted.height as u16, ColorType::Rgb)
        .map_err(|_| Blocked("Try a smaller image."))?;
    if out.len() > LIMIT_BYTES {
        return Err(Blocked("Try a smaller image."));
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strided_rgb_unpacks_padded_rows() {
        let mut raw = vec![0u8; 4 * 16];
        // 2x4 RGB with stride 16 (6 bytes data + 10 bytes padding per row)
        for y in 0..4 {
            for x in 0..2 {
                let i = y * 16 + x * 3;
                raw[i] = (y * 10 + x) as u8;
                raw[i + 1] = 100;
                raw[i + 2] = 200;
            }
        }
        let frame = RgbFrame::from_strided_rgb(&raw, 2, 4, 16, 0).unwrap();
        assert_eq!(frame.data.len(), 2 * 4 * 3);
        assert_eq!(&frame.data[0..3], &[0, 100, 200]);
        assert_eq!(&frame.data[18..21], &[30, 100, 200]);
    }

    #[test]
    fn roi_and_downsampled_diffs_detect_changes() {
        let black = RgbFrame::solid(640, 360, [0, 0, 0]);
        let white = RgbFrame::solid(640, 360, [255, 255, 255]);
        assert_eq!(region_mean_abs_diff(&black, &black, 10, 10, 100, 100), 0.0);
        assert!((region_mean_abs_diff(&black, &white, 10, 10, 100, 100) - 255.0).abs() < 1e-6);
        assert!((downsampled_mean_abs_diff(&black, &white, 160, 90) - 255.0).abs() < 1e-6);
    }

    #[test]
    fn jpeg_encode_produces_valid_soi_marker() {
        let frame = RgbFrame::solid(1280, 720, [24, 48, 96]);
        let bytes = encode_jpeg(&frame, 88).unwrap();
        assert!(bytes.starts_with(&[0xff, 0xd8]));
        assert!(bytes.len() <= LIMIT_BYTES);
    }
}
