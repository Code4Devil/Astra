//! Windows adapters.
//!
//! Tauri already maps always-on-top to the HWND owner chain, but we also apply
//! `SetWindowPos(HWND_TOPMOST)` explicitly so the companion survives focus
//! changes from full-screen and UWP surfaces, and so the window keeps its
//! topmost band without being activated.

use super::PlatformInfo;

pub fn enrich(info: &mut PlatformInfo) {
    info.session_type = "win32".into();
    info.desktop = std::env::var("USERNAME").unwrap_or_else(|_| "Windows".into());
    info.compositor = "Desktop Window Manager".into();
    info.transparent_windows = true;
    info.always_on_top = true;
    info.absolute_positioning = true;
    info.global_shortcuts = true;
    info.multi_monitor = true;
    info.autostart = true;
    info.notes.push(
        "Windows: transparent, click-through-capable, always-on-top windows and per-monitor placement are supported through Win32."
            .into(),
    );
}

#[cfg(target_os = "windows")]
pub fn apply_native_window(window: &tauri::WebviewWindow) {
    use windows_sys::Win32::Foundation::HWND;
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        SetWindowPos, HWND_TOPMOST, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE,
    };

    if let Ok(handle) = window.hwnd() {
        unsafe {
            SetWindowPos(
                handle.0 as HWND,
                HWND_TOPMOST,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            );
        }
    }
}
