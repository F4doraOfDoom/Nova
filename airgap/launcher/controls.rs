//! App controls only. The Freefall protocol expects frame geometry for its
//! accessibility table. Use an all-black local placeholder with that aspect
//! ratio. This module has no screen grab or video API and refuses full screen.
//! Window identity, UI Automation, command checks and hooks remain upstream.
use super::jpeg::Jpeg;
use super::probe;
use crate::frame::{Bgra, MAX_EDGE};
use freefall_client_core::backend::{Capture, Frame};
use freefall_client_core::privacy::{CapturePlan, TargetBinding, WindowInfo};
use freefall_client_core::protocol::DisplayInfo;
use windows::Win32::Foundation::{LPARAM, RECT};
use windows::Win32::Graphics::Gdi::{EnumDisplayMonitors, GetMonitorInfoW, HDC, HMONITOR, MONITORINFO};
use windows::Win32::UI::WindowsAndMessaging::MONITORINFOF_PRIMARY;
use windows::core::BOOL;

// INSERT ORIGINAL MONITOR ENUMERATION

pub struct WinCapture {
    monitors: Vec<Monitor>,
    target: TargetBinding,
    jpeg: Jpeg,
    last: Option<(u32, u32, Vec<u8>)>,
}

impl WinCapture {
    pub fn new(target: Option<TargetBinding>) -> Result<WinCapture, String> {
        Ok(WinCapture {
            monitors: monitors(),
            target: target.ok_or("controls mode requires one named app")?,
            jpeg: Jpeg::new()?,
            last: None,
        })
    }
}

impl Capture for WinCapture {
    fn refresh(&mut self) {
        self.monitors = monitors();
    }

    // INSERT ORIGINAL DISPLAY AND WINDOW GEOMETRY

    fn grab(&mut self, _display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        if plan.keep.as_ref().is_none_or(Vec::is_empty) {
            return Err("expected an app-only plan".to_owned());
        }
        let target = self.target;
        let live = super::nova_target::checked_windows(target)?.into_iter().any(|(_, w)| w.on_screen && w.owner == target);
        if !live || probe::start_time(target.pid) != Some(target.start_time) {
            return Err("the selected app changed or has no visible windows".to_owned());
        }
        let [_, _, w, h] = plan.region;
        if !w.is_finite() || !h.is_finite() || w < 1.0 || h < 1.0 {
            return Err("invalid window bounds".to_owned());
        }
        let scale = (f64::from(MAX_EDGE) / w.max(h)).min(1.0);
        let width = ((w * scale).round() as u32).clamp(1, MAX_EDGE);
        let height = ((h * scale).round() as u32).clamp(1, MAX_EDGE);
        if self.last.as_ref().is_none_or(|(x, y, _)| (*x, *y) != (width, height)) {
            let data = self.jpeg.encode(&Bgra::black(width, height))?;
            self.last = Some((width, height, data));
        }
        let jpeg = self.last.as_ref().ok_or("no frame geometry")?.2.clone();
        Ok(Frame { width, height, jpeg, owner: Some(target) })
    }
}

/// Built-in commands with no model configured do not need to read control text.
pub struct Direct;
impl freefall_client_core::backend::Accessibility for Direct {
    fn tree(&mut self, _: TargetBinding, _: [f64; 4], _: [u32; 2]) -> Result<Vec<freefall_client_core::privacy::AxNode>, String> {
        Ok(vec![])
    }
    fn act(
        &mut self,
        _: TargetBinding,
        _: &freefall_client_core::protocol::AxElement,
        _: &freefall_client_core::backend::AxAction,
    ) -> Result<&'static str, String> {
        Err("no control references in built-in mode".to_string())
    }
}
