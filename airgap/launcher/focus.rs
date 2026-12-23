//! Bounded helper invoked by the desktop speech worker before it shows a
//! dictation and again before it types. Field checks never read text.
//! Explicit page transfer reads only the focused web document's URL.
//! A provider can hang. Its lifetime is limited by the calling process.
#[cfg(windows)]
use windows::Win32::System::Com::{
    CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED, CoCreateInstance, CoInitializeEx,
};
#[cfg(windows)]
use windows::Win32::System::Ole::{
    SafeArrayDestroy, SafeArrayGetDim, SafeArrayGetElement, SafeArrayGetElemsize,
    SafeArrayGetLBound, SafeArrayGetUBound,
};
#[cfg(windows)]
use windows::Win32::UI::Accessibility::{
    CUIAutomation, IUIAutomation, IUIAutomationElement, IUIAutomationTextPattern,
    IUIAutomationValuePattern, UIA_DocumentControlTypeId, UIA_EditControlTypeId,
    UIA_IsReadOnlyAttributeId, UIA_IsValuePatternAvailablePropertyId, UIA_TextPatternId,
    UIA_ValuePatternId,
};

#[cfg(windows)]
use windows::Win32::System::Variant::{VARIANT, VT_BOOL};

// UIA represents mixed and unsupported attributes by reserved IUnknown values.
// No coercion: only an explicit canonical VARIANT_BOOL constitutes evidence.
fn boolean(raw: i16) -> Option<bool> {
    match raw {
        0 => Some(false),
        -1 => Some(true),
        _ => None,
    }
}

#[cfg(windows)]
fn explicit_bool(value: &VARIANT) -> Option<bool> {
    // SAFETY: the tag is read first, and VT_BOOL excludes by-ref and array values.
    unsafe {
        let data = &value.Anonymous.Anonymous;
        if data.vt != VT_BOOL {
            return None;
        }
        boolean(data.Anonymous.boolVal.0)
    }
}

fn read_only_matches(
    required: bool,
    has_value: Option<bool>,
    value_read_only: impl FnOnce() -> Option<bool>,
    document_read_only: impl FnOnce() -> Option<bool>,
) -> bool {
    match has_value {
        Some(true) => value_read_only() == Some(required),
        Some(false) => document_read_only() == Some(required),
        None => false,
    }
}

#[cfg(windows)]
fn text_control(el: &IUIAutomationElement, reading: bool) -> Option<()> {
    // SAFETY: owned UIA interfaces are used on the calling MTA. No text is read.
    unsafe {
        let kind = el.CurrentControlType().ok()?;
        if kind != UIA_DocumentControlTypeId && (reading || kind != UIA_EditControlTypeId) {
            return None;
        }
        let available = el
            .GetCurrentPropertyValueEx(UIA_IsValuePatternAvailablePropertyId, true)
            .ok()?;
        read_only_matches(
            reading,
            explicit_bool(&available),
            || {
                let value = el
                    .GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                    .ok()?;
                Some(value.CurrentIsReadOnly().ok()?.as_bool())
            },
            || {
                let text = el
                    .GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId)
                    .ok()?;
                let range = text.DocumentRange().ok()?;
                explicit_bool(&range.GetAttributeValue(UIA_IsReadOnlyAttributeId).ok()?)
            },
        )
        .then_some(())
    }
}

#[cfg(windows)]
fn focused(ui: &IUIAutomation, pid: i32, mode: &str) -> Option<Vec<i32>> {
    // SAFETY: run once in a dedicated MTA process. UIA owns each COM
    // interface. GetRuntimeId returns one owned SAFEARRAY of signed ints.
    unsafe {
        let el = ui.GetFocusedElement().ok()?;
        if el.CurrentProcessId().ok()? != pid
            || el.CurrentIsPassword().ok()?.as_bool()
            || !el.CurrentHasKeyboardFocus().ok()?.as_bool()
            || !el.CurrentIsEnabled().ok()?.as_bool()
        {
            return None;
        }
        match mode {
            "control" => (),
            "document" => text_control(&el, true)?,
            "multiline" => {
                use windows::Win32::UI::WindowsAndMessaging::{GWL_STYLE, GetWindowLongW};
                text_control(&el, false)?;
                // An editable single-line box may submit a Save As dialog.
                // Require a writable document or a native multiline edit.
                if el.CurrentControlType().ok()? != UIA_DocumentControlTypeId {
                    let hwnd = el.CurrentNativeWindowHandle().ok()?;
                    let name = el.CurrentClassName().ok()?.to_string().to_ascii_lowercase();
                    if hwnd.0.is_null()
                        || !(name == "edit" || name.starts_with("richedit"))
                        || GetWindowLongW(hwnd, GWL_STYLE) & 0x0004 == 0
                    {
                        return None;
                    }
                }
            }
            "" | "stream" => text_control(&el, false)?,
            _ => return None,
        }
        runtime_id(&el)
    }
}

#[cfg(windows)]
fn runtime_id(el: &IUIAutomationElement) -> Option<Vec<i32>> {
    // SAFETY: each successful GetRuntimeId returns an owned SAFEARRAY.
    unsafe {
        let arr = el.GetRuntimeId().ok()?;
        if arr.is_null() {
            return None;
        }
        let id = (|| {
            if SafeArrayGetDim(arr) != 1 || SafeArrayGetElemsize(arr) != 4 {
                return None;
            }
            let first = SafeArrayGetLBound(arr, 1).ok()?;
            let last = SafeArrayGetUBound(arr, 1).ok()?;
            if !(0..64).contains(&last.checked_sub(first)?) {
                return None;
            }
            let mut id = Vec::new();
            for i in first..=last {
                let mut value = 0i32;
                SafeArrayGetElement(arr, &i, std::ptr::addr_of_mut!(value).cast()).ok()?;
                id.push(value);
            }
            Some(id)
        })();
        let _ = SafeArrayDestroy(arr);
        id
    }
}

// Reject ambiguous or nested documents, detached elements, and cycles.
// In particular, a toolbar edit has no document ancestor. Never read it.
enum PageNode<T> {
    Root,
    Child { parent: T, document: bool },
}

fn page_ancestor<T>(mut node: T, mut step: impl FnMut(&T) -> Option<PageNode<T>>) -> Option<T> {
    let mut page = None;
    for _ in 0..96 {
        match step(&node)? {
            PageNode::Root => return page,
            PageNode::Child { parent, document } => {
                if document && page.replace(node).is_some() {
                    return None;
                }
                node = parent;
            }
        }
    }
    None
}

fn transferable(address: &str) -> bool {
    address.len() <= 144
        && (address.starts_with("https://") || address.starts_with("http://"))
        && address
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b":/.-_[]".contains(&c))
}

#[cfg(windows)]
fn page_address(ui: &IUIAutomation, pid: i32) -> Option<(Vec<i32>, String)> {
    use windows::Win32::Foundation::HWND;
    use windows::Win32::UI::Accessibility::{
        IUIAutomationLegacyIAccessiblePattern, ROLE_SYSTEM_DOCUMENT,
        UIA_LegacyIAccessiblePatternId, UIA_WindowControlTypeId,
    };
    use windows::Win32::UI::WindowsAndMessaging::GetForegroundWindow;
    let hwnd = HWND(std::env::args().nth(4)?.parse::<usize>().ok()? as *mut _);
    // SAFETY: all COM interfaces are owned by this single-use MTA. Only
    // inspect the foreground root and the focused element's ancestor chain.
    unsafe {
        if hwnd.0.is_null() || GetForegroundWindow() != hwnd {
            return None;
        }
        let root = ui.ElementFromHandle(hwnd).ok()?;
        if root.CurrentNativeWindowHandle().ok()? != hwnd || root.CurrentProcessId().ok()? != pid {
            return None;
        }
        let focus = ui.GetFocusedElement().ok()?;
        if !focus.CurrentHasKeyboardFocus().ok()?.as_bool()
            || focus.CurrentIsPassword().ok()?.as_bool()
        {
            return None;
        }
        let walker = ui.RawViewWalker().ok()?;
        let page = page_ancestor(focus.clone(), |node| {
            if node.CurrentProcessId().ok()? != pid {
                return None;
            }
            if ui.CompareElements(node, &root).ok()?.as_bool() {
                return Some(PageNode::Root);
            }
            let role = node.CurrentControlType().ok()?;
            if role == UIA_WindowControlTypeId {
                return None;
            }
            Some(PageNode::Child {
                parent: walker.GetParentElement(node).ok()?,
                document: role == UIA_DocumentControlTypeId,
            })
        })?;
        if page.CurrentIsOffscreen().ok()?.as_bool()
            || !page.CurrentIsEnabled().ok()?.as_bool()
            || page.CurrentIsPassword().ok()?.as_bool()
        {
            return None;
        }
        let id = runtime_id(&page)?;
        // Web documents expose their location through their accessibility
        // value. Do not consult TextPattern, descendant controls, or names.
        let available = page
            .GetCurrentPropertyValueEx(UIA_IsValuePatternAvailablePropertyId, true)
            .ok()?;
        let value = if explicit_bool(&available)? {
            let pattern = page
                .GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                .ok()?;
            if !pattern.CurrentIsReadOnly().ok()?.as_bool() {
                return None;
            }
            pattern.CurrentValue().ok()?
        } else {
            let legacy = page
                .GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(
                    UIA_LegacyIAccessiblePatternId,
                )
                .ok()?;
            if legacy.CurrentRole().ok()? != ROLE_SYSTEM_DOCUMENT {
                return None;
            }
            legacy.CurrentValue().ok()?
        };
        let address = String::try_from(value).ok()?;
        if !transferable(&address)
            || !ui
                .CompareElements(&focus, &ui.GetFocusedElement().ok()?)
                .ok()?
                .as_bool()
            || runtime_id(&page)? != id
            || GetForegroundWindow() != hwnd
        {
            return None;
        }
        Some((id, address))
    }
}

#[cfg(windows)]
pub fn check() -> i32 {
    let Some(pid) = std::env::args().nth(2).and_then(|s| s.parse().ok()) else {
        return 2;
    };
    // One dedicated MTA. The optional pipe only receives a one-byte challenge,
    // never the user's draft. Reuse the provider to recheck each character.
    use std::io::{Read, Write};
    let Ok(ui): Result<IUIAutomation, _> = (unsafe {
        if CoInitializeEx(None, COINIT_MULTITHREADED).is_err() {
            return 5;
        }
        CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER)
    }) else {
        return 5;
    };
    let mode = std::env::args().nth(3).unwrap_or_default();
    if mode == "page" {
        let Some((id, address)) = page_address(&ui, pid) else {
            return 6;
        };
        let mut out = std::io::stdout().lock();
        for value in id {
            if write!(out, "{value:08x}").is_err() {
                return 6;
            }
        }
        return if write!(out, "\n{address}").is_ok() && out.flush().is_ok() {
            0
        } else {
            6
        };
    }
    let repeated = mode == "stream";
    let mut input = std::io::stdin().lock();
    let mut out = std::io::stdout().lock();
    let mut token = [0u8];
    for _ in 0..160 {
        if repeated && (input.read_exact(&mut token).is_err() || token != [b'?']) {
            break;
        }
        let Some(id) = focused(&ui, pid, &mode) else {
            return 5;
        };
        for value in id {
            if write!(out, "{value:08x}").is_err() {
                return 5;
            }
        }
        if !repeated {
            break;
        }
        if writeln!(out).is_err() || out.flush().is_err() {
            return 5;
        }
    }
    0
}

// Match Python Region.center, including negative virtual monitor coordinates.
fn midpoint(a: i32, b: i32) -> i32 {
    (i64::from(a) + i64::from(b)).div_euclid(2) as i32
}

enum Hit<T> {
    Target,
    Decoration(T),
}

// A provider may return a cycle, a broken parent or an obscuring sibling.
fn reaches_target<T>(mut node: T, mut step: impl FnMut(&T) -> Option<Hit<T>>) -> Option<()> {
    for _ in 0..16 {
        match step(&node)? {
            Hit::Target => return Some(()),
            Hit::Decoration(parent) => node = parent,
        }
    }
    None
}

#[cfg(windows)]
fn belongs_to(
    ui: &IUIAutomation,
    hit: IUIAutomationElement,
    target: &IUIAutomationElement,
    pid: i32,
) -> Option<()> {
    use windows::Win32::UI::Accessibility::{
        UIA_GroupControlTypeId, UIA_ImageControlTypeId, UIA_IsInvokePatternAvailablePropertyId,
        UIA_TextControlTypeId,
    };
    // SAFETY: the element, walker and parents are owned by this MTA.
    unsafe {
        let walker = ui.RawViewWalker().ok()?;
        reaches_target(hit, |node| {
            if node.CurrentProcessId().ok()? != pid
                || node.CurrentIsOffscreen().ok()?.as_bool()
                || node.CurrentIsPassword().ok()?.as_bool()
                || !node.CurrentIsEnabled().ok()?.as_bool()
            {
                return None;
            }
            if ui.CompareElements(node, target).ok()?.as_bool() {
                return Some(Hit::Target);
            }
            // A nested button/link or independent focusable element can
            // consume the click even when its ancestor is the matched label.
            if ![
                UIA_TextControlTypeId,
                UIA_ImageControlTypeId,
                UIA_GroupControlTypeId,
            ]
            .contains(&node.CurrentControlType().ok()?)
                || node.CurrentIsKeyboardFocusable().ok()?.as_bool()
                || explicit_bool(
                    &node
                        .GetCurrentPropertyValueEx(UIA_IsInvokePatternAvailablePropertyId, true)
                        .ok()?,
                )?
            {
                return None;
            }
            Some(Hit::Decoration(walker.GetParentElement(node).ok()?))
        })
    }
}

// Some toolkits expose one WPF button twice, once as an actionable
// control and once as a child Text. An independent caption is a veto.
fn unique_action<T>(
    hits: Vec<(T, bool)>,
    mut attached: impl FnMut(T, &T) -> Option<()>,
) -> Option<T> {
    let (actions, captions): (Vec<_>, _) = hits.into_iter().partition(|(_, action)| *action);
    let [(target, _)] = <[_; 1]>::try_from(actions).ok()?;
    for (caption, _) in captions {
        attached(caption, &target)?;
    }
    Some(target)
}

// Use only the same punctuation equivalents as sight.labels. Conditions
// are exact matches, never wildcard, prefix, or approximate searches.
fn label_stem(name: &str) -> String {
    name.strip_suffix("...")
        .or_else(|| name.strip_suffix('…'))
        .unwrap_or(name)
        .trim_end()
        .replace(['’', '‘', '׳'], "'")
        .replace(['“', '”', '״'], "\"")
}

fn variants(text: &str) -> Vec<String> {
    let mut labels = Vec::new();
    for line in text.lines() {
        let stem = label_stem(line);
        for (apostrophe, left, right) in [
            ('\'', '"', '"'),
            ('’', '“', '”'),
            ('‘', '“', '”'),
            ('׳', '״', '״'),
        ] {
            let mut opening = true;
            let styled: String = stem
                .chars()
                .map(|ch| match ch {
                    '\'' => apostrophe,
                    '"' => {
                        opening = !opening;
                        if opening { right } else { left }
                    }
                    _ => ch,
                })
                .collect();
            for suffix in ["", "...", "…", " ...", " …"] {
                let name = format!("{styled}{suffix}");
                if !labels.contains(&name) {
                    labels.push(name);
                }
            }
        }
    }
    labels
}

// Exit 5 is the sole permission to try OCR. A failed query or even one
// inaccessible/offscreen match must never be mistaken for a clean miss.
enum Lookup<T> {
    Empty,
    Matched(T),
}

fn report<T>(result: Option<Lookup<T>>, emit: impl FnOnce(T)) -> i32 {
    match result {
        None => 6,
        Some(Lookup::Empty) => 5,
        Some(Lookup::Matched(rect)) => {
            emit(rect);
            0
        }
    }
}

/// Exact label lookup for an explicit voice request. No values, screenshots,
/// names or tree dumps are exported. A duplicate match is never a decision.
#[cfg(windows)]
pub fn locate() -> i32 {
    use std::io::Read;
    use windows::Win32::Foundation::{HWND, POINT, RECT};
    use windows::Win32::UI::Accessibility::{
        PropertyConditionFlags_IgnoreCase, TreeScope_Descendants, UIA_ButtonControlTypeId,
        UIA_CheckBoxControlTypeId, UIA_ComboBoxControlTypeId, UIA_HeaderItemControlTypeId,
        UIA_HyperlinkControlTypeId, UIA_ListItemControlTypeId, UIA_MenuItemControlTypeId,
        UIA_NamePropertyId, UIA_RadioButtonControlTypeId, UIA_SplitButtonControlTypeId,
        UIA_TabItemControlTypeId, UIA_TextControlTypeId, UIA_TreeItemControlTypeId,
    };
    use windows::Win32::UI::WindowsAndMessaging::GetForegroundWindow;
    let mut text = String::new();
    if std::io::stdin()
        .take(257)
        .read_to_string(&mut text)
        .is_err()
        || text.is_empty()
        || text.len() > 256
        || text.chars().any(|c| c.is_control() && c != '\n')
        || !(1..=2).contains(&text.lines().count())
        || text.lines().any(|line| line.trim().is_empty())
    {
        return 2;
    }
    let find = || -> Option<Lookup<(RECT, Vec<i32>)>> {
        let hwnd = HWND(std::env::args().nth(2)?.parse::<usize>().ok()? as *mut _);
        let pid = std::env::args().nth(3)?.parse::<i32>().ok()?;
        // SAFETY: single-use MTA, owned COM interfaces. Bounded by the parent process.
        unsafe {
            if hwnd.0.is_null() || GetForegroundWindow() != hwnd {
                return None;
            }
            CoInitializeEx(None, COINIT_MULTITHREADED).ok().ok()?;
            let ui: IUIAutomation =
                CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER).ok()?;
            let root = ui.ElementFromHandle(hwnd).ok()?;
            if root.CurrentProcessId().ok()? != pid
                || root.CurrentNativeWindowHandle().ok()? != hwnd
            {
                return None;
            }
            // One tree query across all explicit translations and suffixes.
            // Do not accept the first match or count the same provider twice.
            let names = variants(&text);
            let mut conditions = Vec::new();
            for needle in &names {
                conditions.push(Some(
                    ui.CreatePropertyConditionEx(
                        UIA_NamePropertyId,
                        &VARIANT::from(needle.as_str()),
                        PropertyConditionFlags_IgnoreCase,
                    )
                    .ok()?,
                ));
            }
            let cond = ui.CreateOrConditionFromNativeArray(&conditions).ok()?;
            let hits = root.FindAll(TreeScope_Descendants, &cond).ok()?;
            let n = hits.Length().ok()?;
            if n == 0 && GetForegroundWindow() == hwnd {
                return Some(Lookup::Empty);
            }
            if !(1..=12).contains(&n) {
                return None;
            }
            let mut found = Vec::new();
            for i in 0..n {
                let el = hits.GetElement(i).ok()?;
                if el.CurrentIsOffscreen().ok()?.as_bool() {
                    continue;
                }
                if el.CurrentIsPassword().ok()?.as_bool()
                    || !el.CurrentIsEnabled().ok()?.as_bool()
                    || el.CurrentProcessId().ok()? != pid
                {
                    return None;
                }
                let role = el.CurrentControlType().ok()?;
                let actionable = [
                    UIA_ButtonControlTypeId,
                    UIA_HyperlinkControlTypeId,
                    UIA_MenuItemControlTypeId,
                    UIA_TabItemControlTypeId,
                    UIA_CheckBoxControlTypeId,
                    UIA_RadioButtonControlTypeId,
                    UIA_SplitButtonControlTypeId,
                    UIA_ListItemControlTypeId,
                    UIA_TreeItemControlTypeId,
                    UIA_ComboBoxControlTypeId,
                    UIA_HeaderItemControlTypeId,
                ]
                .contains(&role);
                if !actionable && role != UIA_TextControlTypeId {
                    return None;
                }
                let name = String::try_from(el.CurrentName().ok()?).ok()?;
                if !names.iter().any(|v| v.eq_ignore_ascii_case(&name)) {
                    return None;
                }
                found.push(((el, name), actionable));
            }
            let (el, name) = unique_action(found, |(caption, label), (control, name)| {
                if !label_stem(&label).eq_ignore_ascii_case(&label_stem(name)) {
                    return None;
                }
                belongs_to(&ui, caption, control, pid)
            })?;
            let r = el.CurrentBoundingRectangle().ok()?;
            if r.left >= r.right || r.top >= r.bottom {
                return None;
            }
            let id = runtime_id(&el)?;
            let center = POINT {
                x: midpoint(r.left, r.right),
                y: midpoint(r.top, r.bottom),
            };
            belongs_to(&ui, ui.ElementFromPoint(center).ok()?, &el, pid)?;
            if GetForegroundWindow() != hwnd
                || el.CurrentBoundingRectangle().ok()? != r
                || String::try_from(el.CurrentName().ok()?).ok()? != name
                || runtime_id(&el)? != id
            {
                return None;
            }
            Some(Lookup::Matched((r, id)))
        }
    };
    report(find(), |(r, id)| {
        print!("{} {} {} {} ", r.left, r.top, r.right, r.bottom);
        for value in id {
            print!("{value:08x}");
        }
    })
}

// Also runnable on the build host: rustc --edition 2024 --test launcher/focus.rs
#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_one_focused_document_under_the_approved_root() {
        let page = |docs: &[u8]| {
            page_ancestor(3u8, |n| {
                Some(if *n == 0 {
                    PageNode::Root
                } else {
                    PageNode::Child {
                        parent: n - 1,
                        document: docs.contains(n),
                    }
                })
            })
        };
        assert_eq!(page(&[2]), Some(2));
        assert_eq!(page(&[]), None);
        assert_eq!(page(&[1, 3]), None);
        assert_eq!(
            page_ancestor(1, |_| Some(PageNode::Child {
                parent: 1,
                document: false
            })),
            None
        );
        assert_eq!(page_ancestor(1, |_| None), None);
    }

    #[test]
    fn page_transport_drops_private_and_ambiguous_values() {
        assert!(transferable("https://example.invalid:8080/Help"));
        for address in [
            "draft",
            "chrome://settings",
            "file:///doc",
            "https://a?b",
            "https://a#b",
            "https://user@a",
            "http://a/%20",
            "http://a/\n",
        ] {
            assert!(!transferable(address));
        }
    }

    #[test]
    fn explicit_read_only_is_authoritative() {
        for status in [None, Some(true), Some(false)] {
            assert_eq!(
                read_only_matches(
                    false,
                    Some(true),
                    || status,
                    || panic!("fallback after ValuePattern")
                ),
                status == Some(false)
            );
            assert_eq!(
                read_only_matches(
                    false,
                    Some(false),
                    || panic!("unavailable pattern"),
                    || status
                ),
                status == Some(false)
            );
        }
        assert!(!read_only_matches(
            false,
            None,
            || Some(false),
            || Some(false)
        ));
    }

    #[test]
    fn document_navigation_requires_positive_read_only_evidence() {
        for status in [None, Some(true), Some(false)] {
            for value in [Some(false), Some(true), None] {
                assert_eq!(
                    read_only_matches(true, value, || status, || status),
                    value.is_some() && status == Some(true)
                );
            }
        }
        assert!(!read_only_matches(
            true,
            Some(true),
            || Some(false),
            || Some(true)
        ));
    }

    #[test]
    fn malformed_boolean_cannot_grant_editing() {
        for raw in i16::MIN..=i16::MAX {
            assert_eq!(boolean(raw) == Some(false), raw == 0);
            assert_eq!(boolean(raw) == Some(true), raw == -1);
        }
    }

    #[test]
    fn physical_click_matches_python_floor() {
        assert_eq!(midpoint(-81, -40), -61);
        assert_eq!(midpoint(-12, 11), -1);
        assert_eq!(midpoint(i32::MIN, i32::MAX), -1);
        assert_eq!(midpoint(i32::MAX - 1, i32::MAX), i32::MAX - 1);
    }

    #[test]
    fn only_a_matching_descendant_can_share_a_control_name() {
        let dedup = |hits| {
            unique_action(hits, |text, target| {
                reaches_target(text, |node| match node {
                    1 if target == node => Some(Hit::Target),
                    2 => Some(Hit::Decoration(1)),
                    3 => Some(Hit::Decoration(2)),
                    _ => None,
                })
            })
        };
        let save = (1, true);
        let caption = (2, false);
        assert_eq!(dedup(vec![save, caption]), Some(1));
        assert_eq!(dedup(vec![(3, false), save]), Some(1));
        assert_eq!(dedup(vec![caption]), None);
        assert_eq!(dedup(vec![save, (4, false)]), None);
        assert_eq!(dedup(vec![save, caption, (4, true)]), None);
    }

    #[test]
    fn exact_dialog_labels_keep_quotes_and_aliases() {
        assert_eq!(
            variants("Browse…"),
            ["Browse", "Browse...", "Browse…", "Browse ...", "Browse …"]
        );
        assert_eq!(variants("Browse..."), variants("Browse"));
        assert_eq!(variants("Don't Save")[0], "Don't Save");
        assert_eq!(variants("Open \"File\"")[1], "Open \"File\"...");
        assert_ne!(variants("Save"), variants("Save As"));
        assert_eq!(variants("ביטול\ncancel").len(), 10);
        assert!(variants("Don't Save").contains(&"Don’t Save".to_string()));
        assert!(variants("Open \"File\"").contains(&"Open “File”…".to_string()));
    }

    #[test]
    fn same_window_does_not_prove_hit() {
        // Nodes 1 and 2 are clickable siblings. Node 3 is text inside 1.
        let walk = |hit| {
            reaches_target(hit, |node| match node {
                1 => Some(Hit::Target),
                3 => Some(Hit::Decoration(1)),
                4 => Some(Hit::Decoration(3)),
                5 => Some(Hit::Decoration(2)),
                _ => None,
            })
        };
        assert!(walk(1).is_some());
        assert!(walk(4).is_some());
        assert!(walk(2).is_none());
        assert!(walk(5).is_none());
    }

    #[test]
    fn provider_cycle_is_bounded() {
        let mut calls = 0;
        let result = reaches_target(false, |node| {
            calls += 1;
            Some(Hit::Decoration(!node))
        });
        assert!(result.is_none());
        assert_eq!(calls, 16);
    }

    #[test]
    fn only_clean_miss_invites_ocr() {
        let mut sent = vec![];
        for (result, code) in [
            (None, 6),
            (Some(Lookup::Empty), 5),
            (Some(Lookup::Matched(42)), 0),
        ] {
            assert_eq!(report(result, |r| sent.push(r)), code);
        }
        assert_eq!(sent, vec![42]);
    }

    #[cfg(windows)]
    #[test]
    fn no_variant_coercion() {
        assert_eq!(explicit_bool(&VARIANT::default()), None);
        assert_eq!(explicit_bool(&VARIANT::from(0i32)), None);
        assert_eq!(explicit_bool(&VARIANT::from(false)), Some(false));
        assert_eq!(explicit_bool(&VARIANT::from(true)), Some(true));
    }
}
