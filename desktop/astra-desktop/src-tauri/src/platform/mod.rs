//! Platform capability detection and native window adapters.
//!
//! Astra must not assume that every desktop compositor supports transparent,
//! always-on-top, absolutely positioned windows or compositor-level global
//! shortcuts. This module reports what actually works so the UI can explain
//! degraded behaviour instead of failing silently.

use serde::Serialize;

#[cfg(target_os = "linux")]
pub mod linux;
#[cfg(target_os = "windows")]
pub mod windows;

#[derive(Clone, Debug, Serialize)]
pub struct PlatformInfo {
    pub os: String,
    pub session_type: String,
    pub desktop: String,
    pub compositor: String,
    pub transparent_windows: bool,
    pub always_on_top: bool,
    pub absolute_positioning: bool,
    pub global_shortcuts: bool,
    pub multi_monitor: bool,
    pub autostart: bool,
    pub notes: Vec<String>,
    pub hotkey_errors: Vec<String>,
}

pub fn detect() -> PlatformInfo {
    let mut info = PlatformInfo {
        os: std::env::consts::OS.to_string(),
        session_type: "unknown".into(),
        desktop: "unknown".into(),
        compositor: "unknown".into(),
        transparent_windows: false,
        always_on_top: true,
        absolute_positioning: true,
        global_shortcuts: true,
        multi_monitor: true,
        autostart: true,
        notes: Vec::new(),
        hotkey_errors: Vec::new(),
    };

    #[cfg(target_os = "linux")]
    linux::enrich(&mut info);

    #[cfg(target_os = "windows")]
    windows::enrich(&mut info);

    #[cfg(target_os = "macos")]
    {
        info.session_type = "aqua".into();
        info.desktop = "macOS".into();
        info.compositor = "Quartz".into();
        info.transparent_windows = true;
        info.absolute_positioning = false;
        info.global_shortcuts = true;
        info.notes
            .push("macOS does not let a process move windows onto arbitrary coordinates without accessibility permission.".into());
    }

    info
}

/// Applies native, platform-specific always-on-top behaviour the toolkit alone
/// may not cover.
#[allow(unused_variables)]
pub fn apply_native_window(window: &tauri::WebviewWindow) {
    #[cfg(target_os = "windows")]
    windows::apply_native_window(window);

    #[cfg(target_os = "linux")]
    linux::apply_native_window(window);
}

/// Restores the Astra window rules that keep the companion floating on
/// compositors that need explicit rules (Hyprland).
pub fn ensure_compositor_rules() {
    #[cfg(target_os = "linux")]
    linux::ensure_compositor_rules();
}

/// Registers compositor rules for Astra's windows before they are mapped.
/// Rule effects such as float/pin/size are only applied to new surfaces.
pub fn register_window_rules(companion_width: u32) {
    #[cfg(target_os = "linux")]
    linux::register_window_rules(companion_width);
    #[cfg(not(target_os = "linux"))]
    let _ = companion_width;
}

/// Reads a window's global position, which Wayland clients cannot query.
#[allow(unused_variables)]
pub fn window_position(title: &str) -> Option<(i32, i32)> {
    #[cfg(target_os = "linux")]
    {
        return linux::window_position(title);
    }
    #[cfg(not(target_os = "linux"))]
    None
}

/// Resizes a window exactly through the compositor adapter.
#[allow(unused_variables)]
pub fn resize_window(title: &str, width: i32, height: i32) -> bool {
    #[cfg(target_os = "linux")]
    {
        return linux::resize_window(title, width, height);
    }
    #[cfg(not(target_os = "linux"))]
    false
}

/// Moves a window using the compositor adapter when the toolkit cannot.
#[allow(unused_variables)]
pub fn place_window(title: &str, x: i32, y: i32) -> bool {
    #[cfg(target_os = "linux")]
    {
        return linux::place_window(title, x, y);
    }
    #[cfg(not(target_os = "linux"))]
    false
}

/// Applies the complete floating geometry for a window on compositors where
/// tiling rules or late window-rule evaluation would otherwise take over.
#[allow(unused_variables)]
pub fn shape_window(
    title: &str,
    x: i32,
    y: i32,
    width: i32,
    height: i32,
    pin: bool,
) -> bool {
    #[cfg(target_os = "linux")]
    {
        return linux::shape_window(title, x, y, width, height, pin);
    }
    #[cfg(not(target_os = "linux"))]
    false
}
