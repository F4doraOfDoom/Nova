//! Additional Windows checks shared by both Nova clients. Built only in the
//! disposable source tree. No app is ever brought forward by this worker.

use super::{input::WinInput, probe};
use freefall_client_core::backend::Input;
use freefall_client_core::lines::Button;
use freefall_client_core::plan::PlannedEvent;
use freefall_client_core::privacy::{TargetBinding, WindowInfo};
use freefall_client_core::protocol::Mode;
use windows::Win32::Foundation::{HWND, POINT};
use windows::Win32::System::Com::{CLSCTX_INPROC_SERVER, CoCreateInstance};
use windows::Win32::UI::Accessibility::{
    CUIAutomation, IUIAutomation, IUIAutomationElement, IUIAutomationValuePattern,
    UIA_DocumentControlTypeId, UIA_EditControlTypeId, UIA_ValuePatternId,
};
use windows::Win32::UI::Input::KeyboardAndMouse::IsWindowEnabled;
use windows::Win32::UI::WindowsAndMessaging::{
    GA_ROOT, GWL_STYLE, GetAncestor, GetCursorPos, GetForegroundWindow, GetWindowLongW, IsIconic,
    IsWindowVisible, WindowFromPoint,
};

const CHANGED: &str = "nova_focus_changed: approved window is no longer in front";
const UNSAFE: &str = "nova_target_changed: cannot verify the selected control";

const REBOUND: &str = "nova_binding_changed: background window differs from approval";

/// The upstream process lookup must match the exact window selected in
/// Python. No fallback by title, topmost window, foreground or process name.
pub fn background(bound: TargetBinding) -> Result<HWND, String> {
    let spec = std::env::var("NOVA_BACKGROUND").map_err(|_| REBOUND)?;
    let raw = spec
        .split(':')
        .next()
        .and_then(|n| n.parse::<usize>().ok())
        .ok_or(REBOUND)?;
    let root = probe::hwnd(raw as isize);
    // SAFETY: these queries neither activate the window nor change its state.
    if raw == 0
        || spec != format!("{}:{}:{}", raw, bound.pid, bound.start_time)
        || probe::pid_of(root) != bound.pid
        || unsafe { GetAncestor(root, GA_ROOT) } != root
        || !unsafe { IsWindowVisible(root) }.as_bool()
        || unsafe { IsIconic(root) }.as_bool()
        || !unsafe { IsWindowEnabled(root) }.as_bool()
        || probe::start_time(bound.pid) != Some(bound.start_time)
    {
        return Err(REBOUND.into());
    }
    Ok(root)
}

/// Restrict both acting modes to the single approved root in capture and AX.
pub fn checked_windows(bound: TargetBinding) -> Result<Vec<(isize, WindowInfo)>, String> {
    let mut windows = probe::windows();
    let approved = match (
        std::env::var_os("NOVA_BACKGROUND"),
        std::env::var_os("NOVA_FOREGROUND"),
    ) {
        (Some(_), None) => Some(background(bound)?),
        (None, Some(_)) => Some(foreground(bound)?),
        (None, None) => None,
        _ => return Err(REBOUND.into()),
    };
    if let Some(root) = approved {
        // Explorer also owns shell windows. Omit siblings completely from
        // snapshots, including when they appeared after Python's last check.
        windows.retain(|(h, w)| w.owner == bound && w.on_screen && *h == root.0 as isize);
        if windows.len() != 1 {
            return Err(REBOUND.into());
        }
    }
    Ok(windows)
}

/// A focused child control in a sibling window is not a valid destination.
pub fn destination(h: HWND, bound: TargetBinding) -> Result<(), String> {
    let root = background(bound)?;
    // SAFETY: a read-only query on the candidate destination.
    if h.0.is_null() || probe::pid_of(h) != bound.pid || unsafe { GetAncestor(h, GA_ROOT) } != root
    {
        return Err(REBOUND.into());
    }
    Ok(())
}

/// Cached UIA elements can move. Recheck the live ancestry before reading
/// an editable value and again before committing the action.
pub fn background_element(
    ui: &IUIAutomation,
    live: &IUIAutomationElement,
    bound: TargetBinding,
) -> Result<(), String> {
    verify_element(ui, live, bound, true)
}

pub fn verify_element(
    ui: &IUIAutomation,
    live: &IUIAutomationElement,
    bound: TargetBinding,
    background_mode: bool,
) -> Result<(), String> {
    let approved = || {
        if background_mode {
            background(bound)
        } else {
            foreground(bound)
        }
    };
    let hwnd = approved()?;
    // SAFETY: read-only automation queries on this client's MTA.
    unsafe {
        let root = ui.ElementFromHandle(hwnd).map_err(|_| REBOUND)?;
        if root.CurrentNativeWindowHandle().ok() != Some(hwnd) {
            return Err(REBOUND.into());
        }
        let walker = ui.RawViewWalker().map_err(|_| REBOUND)?;
        let mut node = live.clone();
        for _ in 0..64 {
            if node.CurrentProcessId().ok() != Some(bound.pid as i32)
                || node
                    .CurrentIsPassword()
                    .map(|v| v.as_bool())
                    .unwrap_or(true)
                || !node
                    .CurrentIsEnabled()
                    .map(|v| v.as_bool())
                    .unwrap_or(false)
            {
                break;
            }
            if ui
                .CompareElements(&node, &root)
                .map_err(|_| REBOUND)?
                .as_bool()
            {
                if approved()? != hwnd {
                    return Err(REBOUND.into());
                }
                return Ok(());
            }
            node = walker.GetParentElement(&node).map_err(|_| REBOUND)?;
        }
    }
    Err(REBOUND.into())
}

/// A window handle, process id and creation time selected in the consent UI.
/// Check all three before the session and again immediately before input.
pub fn foreground(bound: TargetBinding) -> Result<HWND, String> {
    let spec = std::env::var("NOVA_FOREGROUND").map_err(|_| CHANGED)?;
    let suffix = format!(":{}:{}", bound.pid, bound.start_time);
    if !spec.ends_with(&suffix) || probe::start_time(bound.pid) != Some(bound.start_time) {
        return Err(
            "nova_binding_changed: process identity differs from the approved window".into(),
        );
    }
    // SAFETY: read-only Win32 queries. Never attach or change input queues.
    let h = unsafe { GetForegroundWindow() };
    // An owned dialog needs a fresh approval, even with an identical PID.
    if h.0.is_null()
        || spec != format!("{}:{}:{}", h.0 as usize, bound.pid, bound.start_time)
        || unsafe { GetAncestor(h, GA_ROOT) } != h
        || probe::pid_of(h) != bound.pid
        || probe::start_time(bound.pid) != Some(bound.start_time)
        || !unsafe { IsWindowVisible(h) }.as_bool()
        || unsafe { IsIconic(h) }.as_bool()
        || !unsafe { IsWindowEnabled(h) }.as_bool()
    {
        return Err(CHANGED.into());
    }
    Ok(h)
}

/// Raw background characters are only supported in ordinary native EDIT
/// children. A custom canvas or virtual document needs an explicit UIA action.
pub fn editable_hwnd(h: HWND) -> bool {
    // SAFETY: style and class queries never read field text.
    let style = unsafe { GetWindowLongW(h, GWL_STYLE) } as u32;
    probe::class_name(h).eq_ignore_ascii_case("edit")
        && style & 0x40000000 != 0 // WS_CHILD, also excludes query failure
        && style & (0x20 | 0x800) == 0 // ES_PASSWORD, ES_READONLY
}

pub struct DriveField {
    ui: IUIAutomation,
    original: IUIAutomationElement,
}

impl DriveField {
    pub fn capture(bound: TargetBinding) -> Result<Self, String> {
        // SAFETY: win::init initialized this thread's MTA.
        let ui: IUIAutomation =
            unsafe { CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER) }
                .map_err(|_| UNSAFE)?;
        let original = unsafe { ui.GetFocusedElement() }.map_err(|_| UNSAFE)?;
        let this = Self { ui, original };
        this.verify(bound)?;
        Ok(this)
    }

    pub fn unchanged(&self, bound: TargetBinding) -> bool {
        self.verify(bound).is_ok()
    }

    fn verify(&self, bound: TargetBinding) -> Result<(), String> {
        // SAFETY: keep both interfaces on this MTA. No text or clipboard access.
        unsafe {
            let el = self.ui.GetFocusedElement().map_err(|_| UNSAFE)?;
            verify_element(&self.ui, &el, bound, false)?;
            let kind = el.CurrentControlType().map_err(|_| UNSAFE)?;
            if (kind != UIA_EditControlTypeId && kind != UIA_DocumentControlTypeId)
                || el.CurrentIsOffscreen().map_err(|_| UNSAFE)?.as_bool()
                || !el.CurrentHasKeyboardFocus().map_err(|_| UNSAFE)?.as_bool()
                || !self
                    .ui
                    .CompareElements(&el, &self.original)
                    .map_err(|_| UNSAFE)?
                    .as_bool()
                || el
                    .GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                    .and_then(|p| p.CurrentIsReadOnly())
                    .map_err(|_| UNSAFE)?
                    .as_bool()
                || !self
                    .ui
                    .CompareElements(&el, &self.ui.GetFocusedElement().map_err(|_| UNSAFE)?)
                    .map_err(|_| UNSAFE)?
                    .as_bool()
            {
                return Err(UNSAFE.into());
            }
        }
        Ok(())
    }
}

pub fn under(point: POINT, bound: TargetBinding, root: HWND) -> bool {
    // SAFETY: non-mutating queries. Never substitute the front window.
    let hit = unsafe { WindowFromPoint(point) };
    !hit.0.is_null()
        && probe::pid_of(hit) == bound.pid
        && unsafe { GetAncestor(hit, GA_ROOT) } == root
}

pub fn check(events: &[PlannedEvent], bound: TargetBinding) -> Result<HWND, String> {
    let root = foreground(bound)?;
    let mut keys = Vec::new();
    let mut pointer = None;
    for event in events {
        match event {
            PlannedEvent::MouseMove { x, y } => {
                if !x.is_finite() || !y.is_finite() {
                    return Err(UNSAFE.into());
                }
                let point = POINT {
                    x: x.floor() as i32,
                    y: y.floor() as i32,
                };
                if !under(point, bound, root) {
                    return Err("nova_target_changed: point outside the approved window".into());
                }
                pointer = Some(point);
            }
            PlannedEvent::MouseDown { .. } | PlannedEvent::Scroll { .. } => {
                // Other batches (a standalone hold or wheel) can lack a move.
                // Enforce the same *window* even within a single process.
                let mut p = POINT::default();
                if let Some(point) = pointer {
                    p = point;
                } else {
                    // SAFETY: p is writable. Never treat a failed read as (0, 0).
                    unsafe { GetCursorPos(&mut p) }.map_err(|_| UNSAFE)?;
                }
                if !under(p, bound, root) {
                    return Err(UNSAFE.into());
                }
            }
            PlannedEvent::KeyDown { key } => keys.push(key.to_ascii_lowercase()),
            // Releasing a held input must remain possible after a focus change.
            PlannedEvent::MouseUp { .. }
            | PlannedEvent::KeyUp { .. }
            | PlannedEvent::Unicode { .. }
            | PlannedEvent::Sleep { .. } => {}
        }
    }
    let chord = keys.join("+");
    if !matches!(
        chord.as_str(),
        "" | "ctrl+z"
            | "ctrl+y"
            | "ctrl+s"
            | "ctrl+a"
            | "ctrl+f"
            | "ctrl+shift+z"
            | "control+z"
            | "control+y"
            | "control+s"
            | "control+a"
            | "control+f"
            | "control+shift+z"
            | "enter"
            | "return"
            | "tab"
            | "escape"
            | "esc"
            | "space"
            | "backspace"
            | "delete"
            | "del"
            | "up"
            | "down"
            | "left"
            | "right"
            | "home"
            | "end"
            | "pageup"
            | "pagedown"
    ) {
        return Err("nova_shortcut: key is not on the foreground editing list".into());
    }
    Ok(root)
}

/// Invoke and legacy default-action providers may synchronously open modal
/// dialogs, hang or raise foreign exceptions. Do not call them from Rust.
/// Verify the *live UIA element* at the same physical midpoint before a
/// single private click. Never retry an ambiguous action.
pub fn button(
    ui: &IUIAutomation,
    live: &IUIAutomationElement,
    bound: TargetBinding,
    background: bool,
    epoch: u64,
) -> Result<&'static str, String> {
    // SAFETY: these are read-only COM calls on the client's MTA. All
    // interfaces remain on this thread. Fail closed on any missing value.
    let (x, y) = unsafe {
        if live.CurrentProcessId().ok() != Some(bound.pid as i32)
            || live
                .CurrentIsPassword()
                .map(|v| v.as_bool())
                .unwrap_or(true)
            || live
                .CurrentIsOffscreen()
                .map(|v| v.as_bool())
                .unwrap_or(true)
            || !live
                .CurrentIsEnabled()
                .map(|v| v.as_bool())
                .unwrap_or(false)
        {
            return Err(UNSAFE.into());
        }
        let r = live.CurrentBoundingRectangle().map_err(|_| UNSAFE)?;
        let old = live.CachedBoundingRectangle().map_err(|_| UNSAFE)?;
        if r != old || r.right <= r.left || r.bottom <= r.top {
            return Err(UNSAFE.into());
        }
        let p = POINT {
            x: r.left.midpoint(r.right),
            y: r.top.midpoint(r.bottom),
        };
        let mut hit = ui.ElementFromPoint(p).map_err(|_| UNSAFE)?;
        let mut matched = false;
        for _ in 0..5 {
            if hit.CurrentProcessId().ok() != Some(bound.pid as i32)
                || hit.CurrentIsPassword().map(|v| v.as_bool()).unwrap_or(true)
            {
                break;
            }
            if ui
                .CompareElements(&hit, live)
                .map_err(|_| UNSAFE)?
                .as_bool()
            {
                matched = true;
                break;
            }
            hit = ui
                .ControlViewWalker()
                .map_err(|_| UNSAFE)?
                .GetParentElement(&hit)
                .map_err(|_| UNSAFE)?;
        }
        if !matched {
            return Err(UNSAFE.into());
        }
        (f64::from(p.x), f64::from(p.y))
    };
    let mode = if background {
        Mode::Background
    } else {
        Mode::Drive
    };
    let events = [
        PlannedEvent::MouseMove { x, y },
        PlannedEvent::MouseDown {
            button: Button::Left,
        },
        PlannedEvent::MouseUp {
            button: Button::Left,
        },
    ];
    let mut input = WinInput::default();
    crate::keys::uninterrupted(epoch, super::monitor::user_input_count())?;
    let result = input.post(&events, mode, Some(bound));
    if result.is_err() && !background {
        let _ = input.let_go();
    }
    result.map(|_| "nova-checked-button")
}
