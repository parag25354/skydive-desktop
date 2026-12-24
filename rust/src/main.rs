use std::io::{self, IsTerminal, Write};
use std::process::ExitCode;
use std::time::Instant;

use base64::Engine as _;
use base64::engine::general_purpose::STANDARD as BASE64;
use clap::{Parser, Subcommand};

use skydive_core::control::parse_command;
use skydive_core::doctor::diagnose;
use skydive_core::grant::OFF_STATUS;
use skydive_core::imaging::{
    RgbFrame, downsampled_mean_abs_diff, encode_jpeg, region_mean_abs_diff, resize_fit,
};
use skydive_core::ipc;
use skydive_core::mcp::{self, open_local_panel};

#[derive(Parser)]
#[command(
    name = "skydive-rs",
    version = mcp::SERVER_VERSION,
    about = "High-performance Rust MCP server, IPC client, diagnostics, and imaging engine for Skydive Desktop"
)]
struct Cli {
    #[command(subcommand)]
    command: Commands,
}

#[derive(Subcommand)]
enum Commands {
    /// Run the native JSON-RPC 2.0 MCP server over stdio (drop-in replacement for server.py)
    Mcp,
    /// Query current local sharing status over the per-user Unix socket
    Status,
    /// Read one approved JPEG frame from an active sharing session
    Read {
        /// Base64-encode the JPEG output for chat transport
        #[arg(long)]
        base64: bool,
    },
    /// Send one validated desktop control action (`click X Y`, `move X Y`, `type TEXT`, etc.)
    Act {
        /// Quoted desktop action command
        action: String,
    },
    /// Immediately revoke active local sharing and input grants
    Stop,
    /// Show or launch the local Skydive approval panel
    Panel,
    /// Run native Linux Wayland/portal/PipeWire diagnostics
    Doctor {
        #[arg(long)]
        json: bool,
    },
    /// Benchmark native Rust image diff, downsampling, resize, and JPEG encoding (1920x1080)
    Bench {
        #[arg(long, default_value_t = 30)]
        iterations: usize,
    },
}

#[tokio::main]
async fn main() -> ExitCode {
    let cli = Cli::parse();

    match cli.command {
        Commands::Mcp => match mcp::serve_stdio() {
            Ok(()) => ExitCode::SUCCESS,
            Err(err) => {
                eprintln!("skydive-rs mcp error: {err}");
                ExitCode::FAILURE
            }
        },
        Commands::Status => match ipc::request("status") {
            Ok(data) => {
                println!("{}", String::from_utf8_lossy(&data));
                ExitCode::SUCCESS
            }
            Err(_) => {
                eprintln!("{OFF_STATUS}");
                ExitCode::FAILURE
            }
        },
        Commands::Stop => match ipc::request("stop") {
            Ok(data) => {
                println!("{}", String::from_utf8_lossy(&data));
                ExitCode::SUCCESS
            }
            Err(_) => {
                eprintln!("{OFF_STATUS}");
                ExitCode::FAILURE
            }
        },
        Commands::Panel => {
            println!("{}", open_local_panel());
            ExitCode::SUCCESS
        }
        Commands::Read { base64 } => {
            if io::stdout().is_terminal() {
                eprintln!("Pipe the image to a viewer or use the Codex tool.");
                return ExitCode::from(2);
            }
            match ipc::request("view") {
                Ok(data) => {
                    let mut out = io::stdout().lock();
                    let res = if base64 {
                        out.write_all(BASE64.encode(&data).as_bytes())
                    } else {
                        out.write_all(&data)
                    };
                    if res.is_ok() {
                        ExitCode::SUCCESS
                    } else {
                        ExitCode::FAILURE
                    }
                }
                Err(_) => {
                    eprintln!("{OFF_STATUS}");
                    ExitCode::FAILURE
                }
            }
        }
        Commands::Act { action } => {
            if parse_command(&action).is_err() {
                eprintln!("Check the command and control session.");
                return ExitCode::from(2);
            }
            match ipc::request(&format!("act {action}")) {
                Ok(data) => {
                    let text = String::from_utf8_lossy(&data);
                    println!("{text}");
                    if text == "Done" {
                        ExitCode::SUCCESS
                    } else {
                        ExitCode::FAILURE
                    }
                }
                Err(_) => {
                    eprintln!("Check the command and control session.");
                    ExitCode::FAILURE
                }
            }
        }
        Commands::Doctor { json } => {
            let report = diagnose().await;
            if json {
                println!("{}", serde_json::to_string_pretty(&report).unwrap());
            } else {
                println!(
                    "Skydive Doctor · {} / {} ({}) · compositor={} · gst+pipewire={} · ScreenCast v{} · RemoteDesktop v{}",
                    report.distro,
                    report.desktop,
                    report.session,
                    report.compositor,
                    report.gstreamer_pipewire,
                    report.screen_cast_version,
                    report.remote_desktop_version,
                );
                println!("Next: {}", report.next);
            }
            ExitCode::SUCCESS
        }
        Commands::Bench { iterations } => {
            run_bench(iterations);
            ExitCode::SUCCESS
        }
    }
}

fn run_bench(iterations: usize) {
    // Synthetic 1920x1080 desktop-like gradient frame
    let w = 1920u32;
    let h = 1080u32;
    let mut data_a = vec![0u8; (w * h * 3) as usize];
    for y in 0..h {
        for x in 0..w {
            let i = ((y * w + x) * 3) as usize;
            data_a[i] = (x & 0xff) as u8;
            data_a[i + 1] = (y & 0xff) as u8;
            data_a[i + 2] = ((x ^ y) & 0xff) as u8;
        }
    }
    let mut data_b = data_a.clone();
    data_b[500 * (w as usize) * 3 + 900 * 3] ^= 0x10;

    let frame_a = RgbFrame::new(w, h, data_a).unwrap();
    let frame_b = RgbFrame::new(w, h, data_b).unwrap();

    let t0 = Instant::now();
    let mut acc = 0.0;
    for _ in 0..iterations {
        acc += region_mean_abs_diff(&frame_a, &frame_b, 835, 475, 965, 525);
    }
    let roi_ms = t0.elapsed().as_secs_f64() * 1000.0 / (iterations as f64);

    let t1 = Instant::now();
    for _ in 0..iterations {
        acc += downsampled_mean_abs_diff(&frame_a, &frame_b, 160, 90);
    }
    let ds_ms = t1.elapsed().as_secs_f64() * 1000.0 / (iterations as f64);

    let t2 = Instant::now();
    let mut resized = frame_a.clone();
    for _ in 0..iterations {
        resized = resize_fit(&frame_a, 1280, 960);
    }
    let resize_ms = t2.elapsed().as_secs_f64() * 1000.0 / (iterations as f64);

    let t3 = Instant::now();
    let mut jpeg_len = 0usize;
    for _ in 0..iterations {
        jpeg_len = encode_jpeg(&resized, 88).unwrap().len();
    }
    let jpeg_ms = t3.elapsed().as_secs_f64() * 1000.0 / (iterations as f64);

    println!(
        "Rust benchmark ({iterations} iters on 1920x1080, acc={acc:.4}, jpeg={jpeg_len} B):"
    );
    println!("  ROI diff (130x50):        {roi_ms:.3} ms/frame");
    println!("  Downsample diff (160x90): {ds_ms:.3} ms/frame");
    println!("  Resize 1080p -> 720p:     {resize_ms:.3} ms/frame");
    println!("  JPEG encode (q=88):       {jpeg_ms:.3} ms/frame");
}
