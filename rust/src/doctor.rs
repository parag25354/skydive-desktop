use std::collections::HashMap;
use std::fs;

use serde::Serialize;

use crate::capture::gstreamer_plugins_available;
use crate::portal::probe_portal_properties;

#[derive(Debug, Serialize)]
pub struct DiagnosticReport {
    pub distro: String,
    pub desktop: String,
    pub session: String,
    pub compositor: String,
    pub backend: String,
    pub gstreamer_pipewire: bool,
    pub screen_cast_version: u32,
    pub remote_desktop_version: u32,
    pub monitor_available: bool,
    pub embedded_cursor: bool,
    pub pointer_offered: bool,
    pub keyboard_offered: bool,
    pub portal_backend: String,
    pub next: String,
}

pub fn detect_session_type() -> &'static str {
    let wayland = std::env::var("WAYLAND_DISPLAY").unwrap_or_default();
    let xdg_type = std::env::var("XDG_SESSION_TYPE").unwrap_or_default();
    if !wayland.is_empty() || xdg_type == "wayland" {
        return "wayland";
    }
    let display = std::env::var("DISPLAY").unwrap_or_default();
    if !display.is_empty() && (xdg_type.is_empty() || xdg_type == "x11") {
        return "x11";
    }
    "unknown"
}

fn detect_distro() -> String {
    let Ok(content) = fs::read_to_string("/etc/os-release") else {
        return "other".to_string();
    };
    for line in content.lines() {
        if let Some(val) = line.strip_prefix("ID=") {
            return val.trim_matches('"').to_string();
        }
    }
    "other".to_string()
}

fn detect_desktop() -> String {
    let raw = std::env::var("XDG_CURRENT_DESKTOP").unwrap_or_default();
    let parts: Vec<String> = raw.split(':').map(|s| s.to_ascii_lowercase()).collect();
    for candidate in ["KDE", "GNOME", "XFCE", "Cinnamon", "sway", "Hyprland"] {
        if parts.iter().any(|p| p == &candidate.to_ascii_lowercase()) {
            return candidate.to_string();
        }
    }
    "other".to_string()
}

pub async fn diagnose() -> DiagnosticReport {
    let distro = detect_distro();
    let desktop = detect_desktop();
    let session = detect_session_type().to_string();
    let gst = gstreamer_plugins_available();

    let props = if session == "wayland" {
        probe_portal_properties().await.unwrap_or_default()
    } else {
        HashMap::new()
    };

    let sc = props.get("org.freedesktop.portal.ScreenCast");
    let rd = props.get("org.freedesktop.portal.RemoteDesktop");

    let sc_ver = sc.and_then(|m| m.get("version").copied()).unwrap_or(0);
    let rd_ver = rd.and_then(|m| m.get("version").copied()).unwrap_or(0);
    let source_types = sc
        .and_then(|m| m.get("AvailableSourceTypes").copied())
        .unwrap_or(0);
    let cursor_modes = sc
        .and_then(|m| m.get("AvailableCursorModes").copied())
        .unwrap_or(0);
    let device_types = rd
        .and_then(|m| m.get("AvailableDeviceTypes").copied())
        .unwrap_or(0);

    let monitor_available = (source_types & 1) != 0;
    let embedded_cursor = (cursor_modes & 2) != 0;
    let pointer_offered = (device_types & 2) != 0;
    let keyboard_offered = (device_types & 1) != 0;

    let compositor = match desktop.as_str() {
        "KDE" if session == "wayland" => "KWin".to_string(),
        "GNOME" if session == "wayland" => "Mutter".to_string(),
        _ if std::env::var_os("HYPRLAND_INSTANCE_SIGNATURE").is_some() => "Hyprland".to_string(),
        _ if std::env::var_os("SWAYSOCK").is_some() => "Sway".to_string(),
        _ => "unknown".to_string(),
    };

    let backend = match session.as_str() {
        "wayland" => "portal",
        "x11" => "x11",
        _ => "none",
    }
    .to_string();

    let portal_backend = match desktop.as_str() {
        "KDE" => "xdg-desktop-portal-kde",
        "GNOME" => "xdg-desktop-portal-gnome",
        "XFCE" => "xdg-desktop-portal-gtk",
        "Cinnamon" => "xdg-desktop-portal-xapp",
        "Hyprland" => "xdg-desktop-portal-hyprland",
        "sway" => "xdg-desktop-portal-wlr",
        _ => "Check your compositor",
    }
    .to_string();

    let next = if session == "wayland" {
        if monitor_available && gst {
            if device_types == 0 {
                "Choose Connect and approve one monitor. Capture only. Remote input is unavailable."
            } else {
                "Ready: portal ScreenCast + RemoteDesktop and PipeWire/GStreamer are available."
            }
        } else {
            "Check your xdg-desktop-portal backend and PipeWire/GStreamer plugins."
        }
    } else if session == "x11" {
        "X11 session detected (view-only capture available)."
    } else {
        "Open a terminal inside your graphical desktop session."
    }
    .to_string();

    DiagnosticReport {
        distro,
        desktop,
        session,
        compositor,
        backend,
        gstreamer_pipewire: gst,
        screen_cast_version: sc_ver,
        remote_desktop_version: rd_ver,
        monitor_available,
        embedded_cursor,
        pointer_offered,
        keyboard_offered,
        portal_backend,
        next,
    }
}
