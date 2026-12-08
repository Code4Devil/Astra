//! Astra 3.0 — living desktop companion shell.
//!
//! The Rust layer only owns windows, placement, shortcuts and local layout; all
//! intelligence stays in the existing Python daemon, reached over its REST/SSE
//! boundary.

use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;
use std::sync::Mutex;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{
    AppHandle, Emitter, LogicalSize, Manager, PhysicalPosition, WebviewUrl, WebviewWindow,
    WebviewWindowBuilder, WindowEvent,
};
use tauri_plugin_autostart::ManagerExt as AutostartManagerExt;
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut, ShortcutState};

mod platform;

const PANEL_W: i32 = 404;
const PANEL_H: i32 = 568;
const BUBBLE_W: i32 = 372;
const BUBBLE_H: i32 = 160;
const COMPANION_BASE_W: f64 = 168.0;
const COMPANION_BASE_H: f64 = 190.0;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Layout {
    pub x: i32,
    pub y: i32,
    pub size: u32,
    pub visible: bool,
}

impl Default for Layout {
    fn default() -> Self {
        Self {
            x: 120,
            y: 120,
            size: 168,
            visible: true,
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct HotkeyConfig {
    pub voice: String,
    pub panel: String,
    pub toggle: String,
}

impl Default for HotkeyConfig {
    fn default() -> Self {
        Self {
            voice: "CTRL+ALT+SPACE".into(),
            panel: "CTRL+ALT+A".into(),
            toggle: "CTRL+ALT+H".into(),
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct BubblePayload {
    pub text: String,
    pub kind: String,
    pub title: Option<String>,
    pub duration_ms: u64,
}

#[derive(Default)]
pub struct AppState {
    layout: Mutex<Layout>,
    hotkeys: Mutex<HotkeyConfig>,
    hotkey_errors: Mutex<Vec<String>>,
    last_bubble: Mutex<Option<BubblePayload>>,
}

fn state_dir(app: &AppHandle, file: &str) -> Option<PathBuf> {
    app.path()
        .app_config_dir()
        .ok()
        .map(|dir| dir.join(file))
}

fn load_json<T: for<'de> Deserialize<'de>>(app: &AppHandle, file: &str) -> Option<T> {
    let path = state_dir(app, file)?;
    let raw = fs::read_to_string(path).ok()?;
    serde_json::from_str(&raw).ok()
}

fn save_json<T: Serialize>(app: &AppHandle, file: &str, value: &T) {
    if let Some(path) = state_dir(app, file) {
        if let Some(parent) = path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        if let Ok(raw) = serde_json::to_string_pretty(value) {
            let _ = fs::write(path, raw);
        }
    }
}

fn save_layout(app: &AppHandle, layout: &Layout) {
    save_json(app, "desktop-layout.json", layout);
}

fn companion_rect(app: &AppHandle) -> (i32, i32, i32, i32) {
    let layout = app.state::<AppState>().layout.lock().unwrap().clone();
    let height = (layout.size as f64 * COMPANION_BASE_H / COMPANION_BASE_W) as i32;

    // Wayland clients cannot read their own global position, so ask the
    // compositor adapter when available.
    if let Some((x, y)) = platform::window_position("AstraCompanion") {
        return (x, y, layout.size as i32, height);
    }

    if let Some(win) = app.get_webview_window("companion") {
        if let (Ok(pos), Ok(size)) = (win.outer_position(), win.outer_size()) {
            if (pos.x != 0 || pos.y != 0) && size.width > 1 && size.height > 1 {
                return (pos.x, pos.y, size.width as i32, size.height as i32);
            }
        }
    }
    (layout.x, layout.y, layout.size as i32, height)
}

fn monitor_bounds_for(app: &AppHandle, x: i32, y: i32) -> Option<(i32, i32, i32, i32)> {
    let monitors = app.available_monitors().ok()?;
    let chosen = monitors
        .iter()
        .find(|monitor| {
            let pos = monitor.position();
            let size = monitor.size();
            x >= pos.x
                && x < pos.x + size.width as i32
                && y >= pos.y
                && y < pos.y + size.height as i32
        })
        .or_else(|| monitors.first())?;
    let pos = chosen.position();
    let size = chosen.size();
    Some((pos.x, pos.y, size.width as i32, size.height as i32))
}

fn apply_position(win: &WebviewWindow, title: &str, x: i32, y: i32) {
    if platform::place_window(title, x, y) {
        return;
    }
    let _ = win.set_position(PhysicalPosition::new(x, y));
}

/// Wayland maps surfaces asynchronously, so a freshly built window is not yet
/// visible to compositor queries. Retry until the geometry can be applied, then
/// re-assert the client size now that the surface is floating.
fn schedule_geometry(
    app: AppHandle,
    label: &'static str,
    title: &'static str,
    x: i32,
    y: i32,
    width: i32,
    height: i32,
    pin: bool,
) {
    std::thread::spawn(move || {
        for _ in 0..80 {
            if platform::shape_window(title, x, y, width, height, pin) {
                std::thread::sleep(std::time::Duration::from_millis(140));
                if let Some(win) = app.get_webview_window(label) {
                    let _ = win.set_position(PhysicalPosition::new(x, y));
                    let _ = win.set_size(LogicalSize::new(width as f64, height as f64));
                    platform::resize_window(title, width, height);
                    platform::shape_window(title, x, y, width, height, pin);
                }
                if label == "companion" {
                    reposition_open_panel(&app);
                }
                return;
            }
            std::thread::sleep(std::time::Duration::from_millis(100));
        }
    });
}

fn corner_layout(app: &AppHandle) -> Option<Layout> {
    // On Wayland `primary_monitor()` can stay empty; `available_monitors()` is
    // populated with the real outputs.
    let available = app.available_monitors().unwrap_or_default();
    let monitor = app
        .primary_monitor()
        .ok()
        .flatten()
        .or_else(|| available.first().cloned())?;
    let pos = monitor.position();
    let size = monitor.size();
    // Monitor data can be unavailable very early in startup; never derive an
    // off-screen position from an empty geometry.
    if size.width <= 320 || size.height <= 320 {
        return None;
    }
    Some(Layout {
        x: pos.x + size.width as i32 - 208,
        y: pos.y + size.height as i32 - 268,
        size: 168,
        visible: true,
    })
}

fn default_layout(app: &AppHandle) -> Layout {
    corner_layout(app).unwrap_or_default()
}

fn place_panel(app: &AppHandle, win: &WebviewWindow) -> (i32, i32) {
    let (cx, cy, cw, ch) = companion_rect(app);
    let mut x = cx + cw + 10;
    let mut y = cy - 28;

    if let Some((mx, my, mw, mh)) = monitor_bounds_for(app, cx + cw / 2, cy + ch / 2) {
        if x + PANEL_W > mx + mw - 8 {
            x = cx - PANEL_W - 10;
        }
        if x < mx + 8 {
            x = mx + 8;
        }
        let max_y = (my + mh - PANEL_H - 8).max(my + 8);
        y = y.clamp(my + 8, max_y);
    }

    apply_position(win, "AstraPanel", x, y);
    (x, y)
}

fn place_bubble(app: &AppHandle, win: &WebviewWindow) -> (i32, i32) {
    let (cx, cy, cw, _ch) = companion_rect(app);
    let mut x = cx + cw / 2 - BUBBLE_W / 2;
    let mut y = cy - BUBBLE_H + 8;

    if let Some((mx, my, mw, mh)) = monitor_bounds_for(app, cx + cw / 2, cy) {
        x = x.clamp(mx + 8, (mx + mw - BUBBLE_W - 8).max(mx + 8));
        if y < my + 8 {
            y = my + 8;
        }
        let max_y = (my + mh - BUBBLE_H - 8).max(my + 8);
        y = y.min(max_y);
    }

    apply_position(win, "AstraBubble", x, y);
    (x, y)
}

fn reposition_open_panel(app: &AppHandle) {
    let Some(panel) = app.get_webview_window("panel") else {
        return;
    };
    if !panel.is_visible().unwrap_or(false) {
        return;
    }
    let (x, y) = place_panel(app, &panel);
    let _ = panel.set_position(PhysicalPosition::new(x, y));
    let _ = panel.set_size(LogicalSize::new(PANEL_W as f64, PANEL_H as f64));
    schedule_geometry(
        app.clone(),
        "panel",
        "AstraPanel",
        x,
        y,
        PANEL_W,
        PANEL_H,
        false,
    );
}

fn create_companion_window(app: &AppHandle, layout: &Layout) -> Result<WebviewWindow, String> {
    if let Some(existing) = app.get_webview_window("companion") {
        return Ok(existing);
    }
    let width = layout.size as f64;
    let height = width * COMPANION_BASE_H / COMPANION_BASE_W;
    let win = WebviewWindowBuilder::new(app, "companion", WebviewUrl::App("index.html".into()))
        .title("AstraCompanion")
        .inner_size(width, height)
        .min_inner_size(120.0, 140.0)
        .max_inner_size(340.0, 400.0)
        .resizable(true)
        .decorations(false)
        .transparent(true)
        .always_on_top(true)
        .skip_taskbar(true)
        .shadow(false)
        .focused(false)
        .visible(true)
        .build()
        .map_err(|err| err.to_string())?;
    platform::apply_native_window(&win);
    Ok(win)
}

fn ensure_window(
    app: &AppHandle,
    label: &str,
    title: &str,
    width: f64,
    height: f64,
) -> Result<WebviewWindow, String> {
    if let Some(existing) = app.get_webview_window(label) {
        return Ok(existing);
    }

    let floating = label == "panel";
    let win = WebviewWindowBuilder::new(app, label, WebviewUrl::App("index.html".into()))
        .title(title)
        .inner_size(width, height)
        .min_inner_size(320.0, 300.0)
        .resizable(true)
        .decorations(false)
        .transparent(true)
        .always_on_top(floating)
        .skip_taskbar(floating)
        .shadow(false)
        .visible(false)
        .build()
        .map_err(|err| err.to_string())?;

    platform::apply_native_window(&win);
    Ok(win)
}

fn ensure_bubble(app: &AppHandle) -> Result<WebviewWindow, String> {
    if let Some(existing) = app.get_webview_window("bubble") {
        return Ok(existing);
    }
    let win = WebviewWindowBuilder::new(app, "bubble", WebviewUrl::App("index.html".into()))
        .title("AstraBubble")
        .inner_size(BUBBLE_W as f64, BUBBLE_H as f64)
        .resizable(false)
        .decorations(false)
        .transparent(true)
        .always_on_top(true)
        .skip_taskbar(true)
        .shadow(false)
        .focused(false)
        .visible(false)
        .build()
        .map_err(|err| err.to_string())?;
    let _ = win.set_ignore_cursor_events(true);
    Ok(win)
}

pub fn open_panel(app: &AppHandle) -> Result<(), String> {
    let win = ensure_window(app, "panel", "AstraPanel", PANEL_W as f64, PANEL_H as f64)?;
    let (x, y) = place_panel(app, &win);
    let _ = win.show();
    platform::shape_window("AstraPanel", x, y, PANEL_W, PANEL_H, false);
    let _ = win.set_position(PhysicalPosition::new(x, y));
    let _ = win.set_size(LogicalSize::new(PANEL_W as f64, PANEL_H as f64));
    schedule_geometry(
        app.clone(),
        "panel",
        "AstraPanel",
        x,
        y,
        PANEL_W,
        PANEL_H,
        false,
    );
    let _ = win.set_focus();
    let _ = app.emit_to("panel", "astra://panel-opened", ());
    Ok(())
}

pub fn toggle_panel(app: &AppHandle) -> Result<(), String> {
    if let Some(win) = app.get_webview_window("panel") {
        if win.is_visible().unwrap_or(false) {
            let _ = win.hide();
            return Ok(());
        }
    }
    open_panel(app)
}

fn position_restored_companion(app: &AppHandle) -> Result<(), String> {
    let win = app
        .get_webview_window("companion")
        .ok_or_else(|| "companion window is unavailable".to_string())?;
    let layout = app.state::<AppState>().layout.lock().unwrap().clone();

    let width = layout.size as f64;
    let height = width * COMPANION_BASE_H / COMPANION_BASE_W;
    let _ = win.set_size(LogicalSize::new(width, height));

    platform::place_window("AstraCompanion", layout.x, layout.y);
    platform::shape_window(
        "AstraCompanion",
        layout.x,
        layout.y,
        width as i32,
        height as i32,
        true,
    );
    let _ = win.set_position(PhysicalPosition::new(layout.x, layout.y));
    // Re-apply after the compositor has made the surface floating.
    let _ = win.set_size(LogicalSize::new(width, height));
    Ok(())
}

pub fn toggle_companion(app: &AppHandle) -> Result<(), String> {
    let win = app
        .get_webview_window("companion")
        .ok_or_else(|| "companion window is unavailable".to_string())?;
    let visible = win.is_visible().unwrap_or(true);
    if visible {
        let _ = win.hide();
        if let Some(panel) = app.get_webview_window("panel") {
            let _ = panel.hide();
        }
        if let Some(bubble) = app.get_webview_window("bubble") {
            let _ = bubble.hide();
        }
    } else {
        let _ = win.show();
        platform::apply_native_window(&win);
    }
    let state = app.state::<AppState>();
    let mut layout = state.layout.lock().unwrap();
    layout.visible = !visible;
    save_layout(app, &*layout);
    Ok(())
}

fn open_settings_window(app: &AppHandle) -> Result<(), String> {
    let win = ensure_window(app, "settings", "AstraSettings", 900.0, 660.0)?;
    let _ = win.show();
    let _ = win.center();
    if let Ok(Some(monitor)) = app.primary_monitor() {
        let pos = monitor.position();
        let size = monitor.size();
        let x = pos.x + (size.width as i32 - 900) / 2;
        let y = pos.y + (size.height as i32 - 660) / 2;
        let _ = win.set_position(PhysicalPosition::new(x, y));
        platform::shape_window("AstraSettings", x, y, 900, 660, false);
        let _ = win.set_position(PhysicalPosition::new(x, y));
        let _ = win.set_size(LogicalSize::new(900.0, 660.0));
        schedule_geometry(
            app.clone(),
            "settings",
            "AstraSettings",
            x,
            y,
            900,
            660,
            false,
        );
    }
    let _ = win.set_focus();
    Ok(())
}

fn open_expanded_window(app: &AppHandle) -> Result<(), String> {
    let win = ensure_window(app, "expanded", "AstraExpanded", 780.0, 620.0)?;
        let (cx, cy, _cw, _ch) = companion_rect(app);
    if let Some((mx, my, mw, mh)) = monitor_bounds_for(app, cx, cy) {
        let x = (mx + (mw - 780) / 2).max(mx + 8);
        let y = (my + (mh - 620) / 2).max(my + 8);
        apply_position(&win, "AstraExpanded", x, y);
        let _ = win.show();
        platform::shape_window("AstraExpanded", x, y, 780, 620, false);
        let _ = win.set_position(PhysicalPosition::new(x, y));
        let _ = win.set_size(LogicalSize::new(780.0, 620.0));
        schedule_geometry(
            app.clone(),
            "expanded",
            "AstraExpanded",
            x,
            y,
            780,
            620,
            false,
        );
        let _ = win.set_focus();
        return Ok(());
    }
    let _ = win.show();
    let _ = win.set_focus();
    Ok(())
}

fn handle_action(app: &AppHandle, id: &str) {
    match id {
        "panel" => {
            let _ = open_panel(app);
        }
        "toggle" => {
            let _ = toggle_companion(app);
        }
        "settings" => {
            let _ = open_settings_window(app);
        }
        "quit" => app.exit(0),
        _ => {}
    }
}

fn hotkey_matches(accelerator: &str, shortcut: &Shortcut) -> bool {
    accelerator
        .parse::<Shortcut>()
        .map(|parsed| parsed == *shortcut)
        .unwrap_or(false)
}

fn apply_hotkeys(app: &AppHandle, config: &HotkeyConfig) -> Vec<String> {
    let manager = app.global_shortcut();
    let _ = manager.unregister_all();

    let mut errors = Vec::new();
    for (name, accelerator) in [
        ("voice", config.voice.as_str()),
        ("panel", config.panel.as_str()),
        ("toggle", config.toggle.as_str()),
    ] {
        if accelerator.trim().is_empty() {
            continue;
        }
        match accelerator.parse::<Shortcut>() {
            Ok(shortcut) => {
                if let Err(err) = manager.register(shortcut) {
                    errors.push(format!("{name} ({accelerator}): {err}"));
                }
            }
            Err(err) => errors.push(format!("{name} ({accelerator}): {err}")),
        }
    }
    errors
}

// ---------------------------------------------------------------------------
// Commands
// ---------------------------------------------------------------------------

#[tauri::command]
fn get_platform_info(state: tauri::State<AppState>) -> platform::PlatformInfo {
    let mut info = platform::detect();
    info.hotkey_errors = state.hotkey_errors.lock().unwrap().clone();
    info
}

#[tauri::command]
fn get_layout(state: tauri::State<AppState>) -> Layout {
    state.layout.lock().unwrap().clone()
}

#[tauri::command]
fn reset_position(app: AppHandle, state: tauri::State<AppState>) -> Layout {
    let layout = default_layout(&app);
    {
        let mut current = state.layout.lock().unwrap();
        *current = layout.clone();
        save_layout(&app, &*current);
    }
    let _ = position_restored_companion(&app);
    layout
}

#[tauri::command]
fn set_companion_size(app: AppHandle, state: tauri::State<AppState>, size: u32) -> Result<Layout, String> {
    let clamped = size.clamp(120, 280);
    let win = app
        .get_webview_window("companion")
        .ok_or_else(|| "companion window is unavailable".to_string())?;
    let width = clamped as f64;
    let height = width * COMPANION_BASE_H / COMPANION_BASE_W;
    win.set_size(LogicalSize::new(width, height))
        .map_err(|err| err.to_string())?;
    let layout = {
        let mut current = state.layout.lock().unwrap();
        current.size = clamped;
        save_layout(&app, &*current);
        current.clone()
    };
    platform::shape_window(
        "AstraCompanion",
        layout.x,
        layout.y,
        width as i32,
        height as i32,
        true,
    );
    platform::resize_window("AstraCompanion", width as i32, height as i32);
    platform::place_window("AstraCompanion", layout.x, layout.y);
    if let Some(panel) = app.get_webview_window("panel") {
        if panel.is_visible().unwrap_or(false) {
            place_panel(&app, &panel);
        }
    }
    Ok(layout)
}

#[tauri::command]
fn open_panel_command(app: AppHandle) {
    let _ = open_panel(&app);
}

#[tauri::command]
fn close_panel(app: AppHandle) {
    if let Some(win) = app.get_webview_window("panel") {
        let _ = win.hide();
    }
}

#[tauri::command]
fn toggle_panel_command(app: AppHandle) {
    let _ = toggle_panel(&app);
}

#[tauri::command]
fn open_expanded(app: AppHandle) {
    let _ = open_expanded_window(&app);
}

#[tauri::command]
fn open_settings(app: AppHandle) {
    let _ = open_settings_window(&app);
}

#[tauri::command]
fn toggle_companion_command(app: AppHandle) {
    let _ = toggle_companion(&app);
}

#[tauri::command]
fn hide_companion(app: AppHandle) {
    if let Some(win) = app.get_webview_window("companion") {
        let _ = win.hide();
    }
    if let Some(panel) = app.get_webview_window("panel") {
        let _ = panel.hide();
    }
    if let Some(bubble) = app.get_webview_window("bubble") {
        let _ = bubble.hide();
    }
    let state = app.state::<AppState>();
    let mut layout = state.layout.lock().unwrap();
    layout.visible = false;
    save_layout(&app, &*layout);
}

#[tauri::command]
fn close_window(app: AppHandle, label: String) {
    if let Some(win) = app.get_webview_window(&label) {
        let _ = win.hide();
    }
}

#[tauri::command]
fn quit_app(app: AppHandle) {
    app.exit(0);
}

#[tauri::command]
fn set_always_on_top(app: AppHandle, enabled: bool) {
    for label in ["companion", "panel", "expanded", "bubble"] {
        if let Some(win) = app.get_webview_window(label) {
            let _ = win.set_always_on_top(enabled);
            if enabled {
                platform::apply_native_window(&win);
            }
        }
    }
}

#[tauri::command]
fn show_bubble(
    app: AppHandle,
    state: tauri::State<AppState>,
    text: String,
    kind: String,
    title: Option<String>,
    duration_ms: Option<u64>,
) -> Result<(), String> {
    let payload = BubblePayload {
        text,
        kind: kind.clone(),
        title,
        duration_ms: duration_ms.unwrap_or(6500),
    };

    {
        let mut last = state.last_bubble.lock().unwrap();
        *last = Some(payload.clone());
    }

    let win = ensure_bubble(&app)?;
    let (bx, by) = place_bubble(&app, &win);
    let _ = win.show();
    platform::shape_window("AstraBubble", bx, by, BUBBLE_W, BUBBLE_H, false);
    let _ = win.set_position(PhysicalPosition::new(bx, by));
    let _ = win.set_size(LogicalSize::new(BUBBLE_W as f64, BUBBLE_H as f64));
    schedule_geometry(
        app.clone(),
        "bubble",
        "AstraBubble",
        bx,
        by,
        BUBBLE_W,
        BUBBLE_H,
        false,
    );
    let _ = win.set_ignore_cursor_events(true);
    let _ = app.emit_to("bubble", "astra://bubble", payload.clone());
    let _ = app.emit_to("companion", "astra://react", kind);
    Ok(())
}

#[tauri::command]
fn get_bubble(state: tauri::State<AppState>) -> Option<BubblePayload> {
    state.last_bubble.lock().unwrap().clone()
}

#[tauri::command]
fn hide_bubble(app: AppHandle) {
    if let Some(win) = app.get_webview_window("bubble") {
        let _ = win.hide();
    }
}

#[tauri::command]
fn get_hotkeys(state: tauri::State<AppState>) -> HotkeyConfig {
    state.hotkeys.lock().unwrap().clone()
}

#[tauri::command]
fn set_hotkeys(app: AppHandle, state: tauri::State<AppState>, config: HotkeyConfig) -> Vec<String> {
    {
        let mut current = state.hotkeys.lock().unwrap();
        *current = config.clone();
        save_json(&app, "desktop-hotkeys.json", &*current);
    }
    let errors = apply_hotkeys(&app, &config);
    {
        let mut stored = state.hotkey_errors.lock().unwrap();
        *stored = errors.clone();
    }
    errors
}

#[tauri::command]
fn get_session_token() -> Option<String> {
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Ok(explicit) = std::env::var("ASTRA_SESSION_TOKEN_PATH") {
        candidates.push(PathBuf::from(explicit));
    }
    if let Ok(runtime) = std::env::var("XDG_RUNTIME_DIR") {
        candidates.push(PathBuf::from(runtime).join("astra").join("session.token"));
    }
    candidates.push(PathBuf::from("/tmp/astra-1000/session.token"));
    if let Ok(uid) = std::env::var("UID") {
        candidates.push(PathBuf::from(format!("/tmp/astra-{uid}/session.token")));
    }
    if let Ok(local) = std::env::var("LOCALAPPDATA") {
        candidates.push(PathBuf::from(local).join("astra").join("session.token"));
    }
    if let Ok(appdata) = std::env::var("APPDATA") {
        candidates.push(PathBuf::from(appdata).join("astra").join("session.token"));
    }

    // GUI launches often do not export UID; accept any per-user runtime token.
    #[cfg(unix)]
    if let Ok(entries) = fs::read_dir("/tmp") {
        for entry in entries.flatten() {
            let name = entry.file_name();
            if name.to_string_lossy().starts_with("astra-") {
                candidates.push(entry.path().join("session.token"));
            }
        }
    }

    for path in candidates {
        if let Ok(token) = fs::read_to_string(path) {
            let trimmed = token.trim().to_string();
            if !trimmed.is_empty() {
                return Some(trimmed);
            }
        }
    }
    None
}

#[tauri::command]
fn set_autostart(app: AppHandle, enabled: bool) -> Result<bool, String> {
    let manager = app.autolaunch();
    let result = if enabled {
        manager.enable()
    } else {
        manager.disable()
    };
    result.map_err(|err| err.to_string())?;
    manager.is_enabled().map_err(|err| err.to_string())
}

#[tauri::command]
fn get_autostart(app: AppHandle) -> bool {
    app.autolaunch().is_enabled().unwrap_or(false)
}

#[tauri::command]
fn open_data_path(app: AppHandle) -> Result<String, String> {
    let dir = app
        .path()
        .app_config_dir()
        .map_err(|err| err.to_string())?;
    Ok(dir.to_string_lossy().to_string())
}

pub fn run() {
    tauri::Builder::default()
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, shortcut, event| {
                    if event.state() != ShortcutState::Pressed {
                        return;
                    }
                    let state = app.state::<AppState>();
                    let config = state.hotkeys.lock().unwrap().clone();
                    drop(state);

                    if hotkey_matches(&config.voice, shortcut) {
                        let _ = open_panel(app);
                        let _ = app.emit_to("panel", "astra://voice", ());
                    } else if hotkey_matches(&config.panel, shortcut) {
                        let _ = toggle_panel(app);
                    } else if hotkey_matches(&config.toggle, shortcut) {
                        let _ = toggle_companion(app);
                    }
                })
                .build(),
        )
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            None,
        ))
        .setup(|app| {
            let handle = app.handle().clone();

            let saved_layout = load_json::<Layout>(&handle, "desktop-layout.json");
            let layout = saved_layout
                .clone()
                .unwrap_or_else(|| default_layout(&handle));
            let hotkeys = load_json::<HotkeyConfig>(&handle, "desktop-hotkeys.json")
                .unwrap_or_default();

            app.manage(AppState {
                layout: Mutex::new(layout.clone()),
                hotkeys: Mutex::new(hotkeys.clone()),
                hotkey_errors: Mutex::new(Vec::new()),
                last_bubble: Mutex::new(None),
            });

            // Rules must exist before the surface is mapped for float, pin and
            // size to be applied by Hyprland.
            platform::register_window_rules(layout.size);
            if let Err(error) = create_companion_window(&handle, &layout) {
                eprintln!("[astra] could not create companion window: {error}");
            }
            platform::ensure_compositor_rules();
            let _ = position_restored_companion(&handle);
            let initial = handle.state::<AppState>().layout.lock().unwrap().clone();
            let initial_width = initial.size as f64;
            let initial_height = initial_width * COMPANION_BASE_H / COMPANION_BASE_W;
            schedule_geometry(
                handle.clone(),
                "companion",
                "AstraCompanion",
                initial.x,
                initial.y,
                initial_width as i32,
                initial_height as i32,
                true,
            );

            // On a first launch the monitor list may not be populated yet. Wait
            // for a real geometry, then move Astra to the bottom-right corner.
            if saved_layout.is_none() {
                let app_for_corner = handle.clone();
                std::thread::spawn(move || {
                    for _ in 0..60 {
                        if let Some(corner) = corner_layout(&app_for_corner) {
                            {
                                let state = app_for_corner.state::<AppState>();
                                let mut current = state.layout.lock().unwrap();
                                current.x = corner.x;
                                current.y = corner.y;
                                save_layout(&app_for_corner, &current);
                            }
                            let height = corner.size as f64 * COMPANION_BASE_H
                                / COMPANION_BASE_W;
                            schedule_geometry(
                                app_for_corner.clone(),
                                "companion",
                                "AstraCompanion",
                                corner.x,
                                corner.y,
                                corner.size as i32,
                                height as i32,
                                true,
                            );
                            return;
                        }
                        std::thread::sleep(std::time::Duration::from_millis(150));
                    }
                });
            }

            if let Some(companion) = app.get_webview_window("companion") {
                platform::apply_native_window(&companion);

                let app_for_move = handle.clone();
                companion.on_window_event(move |event| match event {
                    WindowEvent::Moved(position) => {
                        if position.x <= 0 && position.y <= 0 {
                            return;
                        }
                        let state = app_for_move.state::<AppState>();
                        let mut layout = state.layout.lock().unwrap();
                        layout.x = position.x;
                        layout.y = position.y;
                        save_layout(&app_for_move, &*layout);
                        drop(layout);

                        if let Some(panel) = app_for_move.get_webview_window("panel") {
                            if panel.is_visible().unwrap_or(false) {
                                place_panel(&app_for_move, &panel);
                            }
                        }
                    }
                    WindowEvent::CloseRequested { api, .. } => {
                        api.prevent_close();
                        let _ = toggle_companion(&app_for_move);
                    }
                    _ => {}
                });
            }

            let errors = apply_hotkeys(&handle, &hotkeys);
            {
                let state = handle.state::<AppState>();
                *state.hotkey_errors.lock().unwrap() = errors.clone();
            }

            // Headless launch targets: useful for compositor keybinds and login
            // items on desktops that do not grant apps global shortcuts.
            let launch_args: Vec<String> = std::env::args().collect();
            if launch_args.iter().any(|arg| arg == "--settings") {
                let _ = open_settings_window(&handle);
            } else if launch_args.iter().any(|arg| arg == "--expanded") {
                let _ = open_expanded_window(&handle);
            } else if launch_args.iter().any(|arg| arg == "--panel") {
                let _ = open_panel(&handle);
            }
            if launch_args.iter().any(|arg| arg == "--voice") {
                let _ = open_panel(&handle);
                let _ = handle.emit_to("panel", "astra://voice", ());
            }

            if let Some(panel) = app.get_webview_window("panel") {
                let app_for_blur = handle.clone();
                panel.on_window_event(move |event| {
                    if let WindowEvent::Focused(false) = event {
                        let _ = app_for_blur.emit_to("panel", "astra://panel-blur", ());
                    }
                });
            }

            // Track the companion's real position so dragging persists and the
            // panel always opens beside it, even where the toolkit reports 0,0.
            let tracker = handle.clone();
            std::thread::spawn(move || {
                let mut last = (i32::MIN, i32::MIN);
                loop {
                    std::thread::sleep(std::time::Duration::from_millis(1500));
                    if let Some((x, y)) = platform::window_position("AstraCompanion") {
                        if (x, y) != last {
                            last = (x, y);
                            let state = tracker.state::<AppState>();
                            let mut layout = state.layout.lock().unwrap();
                            if layout.x != x || layout.y != y {
                                layout.x = x;
                                layout.y = y;
                                save_layout(&tracker, &*layout);
                            }
                        }
                    }
                }
            });

            // Tray: always available, even when compositor-level shortcuts are not.
            let toggle_item = MenuItem::with_id(
                app,
                "toggle",
                "Show / hide Astra",
                true,
                None::<&str>,
            )?;
            let panel_item = MenuItem::with_id(app, "panel", "Open panel", true, None::<&str>)?;
            let settings_item =
                MenuItem::with_id(app, "settings", "Settings…", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "Quit Astra", true, None::<&str>)?;
            let tray_menu =
                Menu::with_items(app, &[&toggle_item, &panel_item, &settings_item, &quit_item])?;

            let mut tray_builder = TrayIconBuilder::with_id("astra-tray")
                .menu(&tray_menu)
                .show_menu_on_left_click(false)
                .tooltip("Astra — living desktop companion");
            if let Some(icon) = app.default_window_icon() {
                tray_builder = tray_builder.icon(icon.clone());
            }
            tray_builder
                .on_menu_event(|app, event| handle_action(app, event.id.as_ref()))
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        let _ = open_panel(tray.app_handle());
                    }
                })
                .build(app)?;

            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_platform_info,
            get_layout,
            reset_position,
            set_companion_size,
            open_panel_command,
            close_panel,
            toggle_panel_command,
            open_expanded,
            open_settings,
            toggle_companion_command,
            hide_companion,
            close_window,
            quit_app,
            set_always_on_top,
            show_bubble,
            get_bubble,
            hide_bubble,
            get_hotkeys,
            set_hotkeys,
            get_session_token,
            set_autostart,
            get_autostart,
            open_data_path,
        ])
        .run(tauri::generate_context!())
        .expect("error while running Astra desktop companion");
}
