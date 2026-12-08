//! Linux adapters.
//!
//! Wayland deliberately forbids clients from choosing their own absolute window
//! position. On Hyprland we therefore place windows through `hyprctl`, while
//! X11 and compositors with an XWayland/window-manager bridge fall back to the
//! toolkit's own `set_position`.

use std::env;
use std::process::Command;

use super::PlatformInfo;

fn env_any(keys: &[&str]) -> Option<String> {
    keys.iter()
        .find_map(|key| env::var(key).ok().filter(|value| !value.trim().is_empty()))
}

pub fn session_type() -> String {
    env_any(&["XDG_SESSION_TYPE"])
        .map(|value| value.to_lowercase())
        .unwrap_or_else(|| "unknown".into())
}

pub fn desktop() -> String {
    env_any(&["XDG_CURRENT_DESKTOP", "DESKTOP_SESSION"])
        .map(|value| value.replace(':', ", "))
        .unwrap_or_else(|| "unknown".into())
}

pub fn is_hyprland() -> bool {
    env::var_os("HYPRLAND_INSTANCE_SIGNATURE").is_some()
        || desktop().to_lowercase().contains("hyprland")
}

pub fn compositor() -> String {
    if is_hyprland() {
        return "Hyprland".into();
    }
    let d = desktop().to_lowercase();
    if d.contains("gnome") {
        return "Mutter (GNOME)".into();
    }
    if d.contains("kde") || d.contains("plasma") {
        return "KWin (KDE Plasma)".into();
    }
    if d.contains("sway") {
        return "Sway".into();
    }
    if d.contains("cosmic") {
        return "COSMIC".into();
    }
    if session_type() == "x11" {
        return "X11 window manager".into();
    }
    "unknown".into()
}

pub fn may_position_windows() -> bool {
    is_hyprland() || session_type() == "x11"
}

pub fn hyprctl_available() -> bool {
    Command::new("hyprctl")
        .arg("version")
        .output()
        .map(|out| out.status.success())
        .unwrap_or(false)
}

fn hypr_dispatch(args: &[String]) -> bool {
    if !is_hyprland() || !hyprctl_available() {
        return false;
    }
    Command::new("hyprctl")
        .arg("dispatch")
        .args(args)
        .output()
        .map(|out| out.status.success())
        .unwrap_or(false)
}

/// Hyprland 0.57+ parses `hyprctl dispatch` through Lua. Window operations are
/// exposed as `hl.dsp.window.*` and accept the live window object. Older
/// releases use the classic dispatcher, so both paths are attempted.
fn hypr_lua(script: &str) -> bool {
    if !is_hyprland() || !hyprctl_available() {
        return false;
    }
    let output = Command::new("hyprctl").arg("repl").arg(script).output();
    match output {
        Ok(out) => {
            let stdout = String::from_utf8_lossy(&out.stdout);
            let stderr = String::from_utf8_lossy(&out.stderr);
            out.status.success()
                && !stdout.contains("error")
                && !stderr.contains("error")
                && stdout.trim() != "missing"
        }
        Err(_) => false,
    }
}

pub fn place_window(title: &str, x: i32, y: i32) -> bool {
    if !is_hyprland() {
        return false;
    }
    let script = format!(
        r#"
local target = nil
for _, w in ipairs(hl.get_windows()) do
  if w.title == "{title}" then target = w end
end
if target then
  hl.dispatch(hl.dsp.window.move({{window=target, x={x}, y={y}}}))
  print("ok")
else
  print("missing")
end
"#
    );
    if hypr_lua(&script) {
        return true;
    }
    let spec = format!("exact {x} {y},title:^{}$", title);
    hypr_dispatch(&["movewindowpixel".into(), spec])
}

/// Reads the global position of a window via Hyprland. x/y are reported as an
/// `at` pair in `hyprctl clients -j`.
pub fn window_position(title: &str) -> Option<(i32, i32)> {
    if !is_hyprland() || !hyprctl_available() {
        return None;
    }
    let output = Command::new("hyprctl").args(["clients", "-j"]).output().ok()?;
    let value: serde_json::Value = serde_json::from_slice(&output.stdout).ok()?;
    for client in value.as_array()? {
        if client["title"] == title {
            let at = client["at"].as_array()?;
            let x = at.first()?.as_i64()? as i32;
            let y = at.get(1)?.as_i64()? as i32;
            return Some((x, y));
        }
    }
    None
}

/// Exact pixel resize through the compositor. Wayland clients cannot size
/// themselves reliably once Hyprland has taken over placement, but the
/// compositor can resize any floating window.
pub fn resize_window(title: &str, width: i32, height: i32) -> bool {
    if !is_hyprland() || !hyprctl_available() {
        return false;
    }
    let script = format!(
        r#"
local target = nil
for _, w in ipairs(hl.get_windows()) do
  if w.title == "{title}" then target = w end
end
if target then
  hl.dispatch(hl.dsp.window.resize({{window=target, x={width}, y={height}}}))
  print("ok")
else
  print("missing")
end
"#
    );
    hypr_lua(&script)
}

fn find_client(title: &str) -> Option<(String, bool, bool)> {
    let output = Command::new("hyprctl").args(["clients", "-j"]).output().ok()?;
    let value: serde_json::Value = serde_json::from_slice(&output.stdout).ok()?;
    for client in value.as_array()? {
        if client["title"] == title {
            let address = client["address"].as_str()?.to_string();
            let floating = client["floating"].as_bool().unwrap_or(false);
            let pinned = client["pinned"].as_bool().unwrap_or(false);
            return Some((address, floating, pinned));
        }
    }
    None
}

/// Makes a window explicitly floating, pins it when requested, then sizes and
/// moves it by address. This is the reliable path on Hyprland: tiling happens
/// before window rules for a newly mapped surface.
pub fn shape_window(
    title: &str,
    x: i32,
    y: i32,
    width: i32,
    height: i32,
    pin: bool,
) -> bool {
    if !is_hyprland() || !hyprctl_available() {
        return false;
    }

    let pin_script = if pin {
        "hl.dispatch(hl.dsp.window.pin({window=target, enable=true}))"
    } else {
        ""
    };

    for _ in 0..10 {
        if find_client(title).is_some() {
            let script = format!(
                r#"
local target = nil
for _, w in ipairs(hl.get_windows()) do
  if w.title == "{title}" then target = w end
end
if target then
  hl.dispatch(hl.dsp.window.float({{window=target, enable=true}}))
  {pin_script}
  hl.dispatch(hl.dsp.window.move({{window=target, x={x}, y={y}}}))
  print("ok")
else
  print("missing")
end
"#
            );
            if hypr_lua(&script) {
                // Client-side size is honoured once the surface is floating.
                return true;
            }
            if let Some((address, floating, pinned)) = find_client(title) {
                if !floating {
                    hypr_dispatch(&["setfloating".into(), format!("address:{address}")]);
                }
                if pin && !pinned {
                    hypr_dispatch(&["pin".into(), format!("address:{address}")]);
                }
                hypr_dispatch(&[
                    "resizewindowpixel".into(),
                    format!("exact {width} {height},address:{address}"),
                ]);
                hypr_dispatch(&[
                    "movewindowpixel".into(),
                    format!("exact {x} {y},address:{address}"),
                ]);
                return true;
            }
        }
        std::thread::sleep(std::time::Duration::from_millis(50));
    }
    false
}

/// Runtime-only Hyprland rules (never written to the user's config file).
/// Hyprland 0.57 removed `windowrulev2`; rules are Lua tables now. They are
/// registered before the surfaces are mapped so float/pin/size apply cleanly.
/// Rules disappear when the compositor restarts, so they are re-applied on
/// every Astra launch.
pub fn ensure_compositor_rules() {
    pin_companion();
}

pub fn register_window_rules(companion_width: u32) {
    if !is_hyprland() || !hyprctl_available() {
        return;
    }
    let height = (companion_width as f64 * 190.0 / 168.0).round() as u32;
    let script = format!(
        r#"
local rules = {{
  {{ name = "astra-companion", match = {{ title = "^AstraCompanion$" }}, float = true, pin = true, size = "{cw} {ch}", no_initial_focus = true, no_anim = true }},
  {{ name = "astra-panel", match = {{ title = "^AstraPanel$" }}, float = true, size = "404 568", no_anim = true }},
  {{ name = "astra-expanded", match = {{ title = "^AstraExpanded$" }}, float = true, size = "780 620", no_anim = true }},
  {{ name = "astra-settings", match = {{ title = "^AstraSettings$" }}, float = true, size = "900 660", no_anim = true }},
  {{ name = "astra-bubble", match = {{ title = "^AstraBubble$" }}, float = true, size = "372 160", no_initial_focus = true, no_anim = true }},
}}
for _, spec in ipairs(rules) do
  hl.window_rule(spec)
end
print("ok")
"#,
        cw = companion_width,
        ch = height
    );
    hypr_lua(&script);
}

/// Hyprland window rules are not applied retroactively to a window that was
/// created before the rule existed, so pin the already-mapped companion once.
fn pin_companion() {
    let output = Command::new("hyprctl")
        .args(["clients", "-j"])
        .output();
    let Ok(output) = output else { return };
    if !output.status.success() {
        return;
    }
    let Ok(clients) = serde_json::from_slice::<serde_json::Value>(&output.stdout) else {
        return;
    };
    let Some(list) = clients.as_array() else { return };
    let Some(companion) = list
        .iter()
        .find(|client| client["title"] == "AstraCompanion")
    else {
        return;
    };
    if companion["pinned"].as_bool() == Some(false) {
        hypr_dispatch(&["pin".into(), "title:^AstraCompanion$".into()]);
    }
}

pub fn apply_native_window(_window: &tauri::WebviewWindow) {
    // GTK/Wayland already honours keep-above for the companion. Hyprland is
    // handled by the pinned runtime rule above.
    ensure_compositor_rules();
}

pub fn enrich(info: &mut PlatformInfo) {
    let session = session_type();
    let de = desktop();
    let comp = compositor();
    let hypr = is_hyprland();

    info.session_type = session.clone();
    info.desktop = de;
    info.compositor = comp;
    info.transparent_windows = session != "tty";
    info.always_on_top = true;
    info.absolute_positioning = may_position_windows();
    info.global_shortcuts = session == "x11";
    info.multi_monitor = true;
    info.autostart = true;

    if hypr {
        info.global_shortcuts = false;
        info.notes.push(
            "Hyprland: companion windows are placed and pinned via hyprctl, so Astra follows you across workspaces. Compositor-level shortcuts are owned by Hyprland rather than the app — use the tray, the character itself, or the panel mic button."
                .into(),
        );
    } else if session == "wayland" {
        info.notes.push(
            "Wayland: applications cannot choose absolute window coordinates. Astra restores its saved position through the compositor where supported; otherwise the compositor places the character."
                .into(),
        );
        info.notes.push(
            "Wayland: compositor-level global shortcuts are not available to sandboxed apps. Use the tray, the panel button, or a compositor keybind that runs 'astra send voice'."
                .into(),
        );
    } else if session == "x11" {
        info.notes.push(
            "X11: transparent, always-on-top and absolute positioning are fully supported.".into(),
        );
    }

    if !hyprctl_available() && hypr {
        info.notes
            .push("hyprctl was not found; window placement falls back to the toolkit.".into());
    }
}
