"""One Windows desktop session for hands-free, push-to-talk and keyboard input."""

from __future__ import annotations

import math
import re
import secrets
import threading
import time
from dataclasses import dataclass, replace

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget

from . import UserError, destinations, media, settings
from .display_guard import DISPLAY, DispatchStop
from .glass import Combo, Tick
from .intent import Assistant
from .listener import listen
from .overlay import HELP, Bar, Display, modes
from .policy import parse
from .replies import Replies
from .spoken_text import phrase
from .voice_commands import QUICK_TABS, WAKE_NAMES, Command
from .workplace import APPLICATIONS, BINDABLE, check_field, same_target

# Keep confirmation distinct from common English homophones ("to", "for", "ate").
CHALLENGE = "35679"
EXPIRY = 15


def displays():
    """Stable Nova numbers, primary first. Never infer a screen from its scale."""
    primary = QApplication.primaryScreen()
    others = sorted(
        (s for s in QApplication.screens() if s != primary),
        key=lambda s: (s.name(), s.geometry().x(), s.geometry().y()),
    )
    return ([primary] if primary else []) + others


def layout_stamp():
    return tuple((s.name(), s.geometry().getRect(), s.devicePixelRatio()) for s in displays())


class Session:
    """Publish the mode, generation and its first permitted sample together."""

    def __init__(self, setting, word="nova"):
        self.word = word
        self.drafts = False
        self.fast_scroll = False
        self.quiet_mic = False
        self.suggest = True
        self.review_veto = True
        self.terms = ()
        self.stop = threading.Event()
        self.setting = setting

    @property
    def setting(self):
        return self.capture[:2]

    @setting.setter
    def setting(self, setting):
        self.capture = (*setting, time.perf_counter())


@dataclass
class Pending:
    plan: object
    digit: str
    expires: float
    meter: object
    screen: object
    from_model: bool = False
    remaining: int = EXPIRY
    mouse_ready: float = math.inf
    repeat: bool = False


def describe(command):
    if command.kind in media.KINDS:
        return media.describe(command.kind, command.value)
    if command.kind in destinations.DESTINATIONS:
        return destinations.describe(command)
    if command.kind == "record":
        return "Start recording a new meeting"
    if command.kind in ("app", "bind"):
        return ("Switch to " if command.kind == "app" else "Remember this window as ") + APPLICATIONS[
            command.value
        ][0]
    if command.kind == "chrome":
        return "Open a blank tab in Chrome"
    if command.kind in ("site", "link", "current_page"):
        return f"Open in Chrome   ·   \u2068{command.value}\u2069"
    if command.kind in ("label", "locate"):
        verb = "Click" if command.kind == "label" else "Point to"
        suffix = f" {command.role}" if command.role else ""
        return f"{verb} “\u2068{command.value}\u2069”{suffix}"
    if command.kind == "type":
        return f"Type “\u2068{command.value}\u2069”"
    if command.kind in ("click", "right", "double"):
        verb = {"click": "Click", "right": "Right-click", "double": "Double-click"}[command.kind]
        return verb + (f" grid position {command.value}" if command.value else " here")
    if command.kind == "key":
        return {
            "mute": "Toggle speaker mute (on ↔ off)",
            "play pause": "Toggle play / pause",
            "full screen": "Toggle full screen",
            "preview pane": "Toggle the preview pane",
            "show desktop": "Show or restore the desktop",
            "enter": "Press Enter · this may send or run the current text",
            "paste": "Paste the clipboard · this may replace your selection",
            "cut": "Cut the selection to the clipboard",
            "delete": "Press Delete · this may remove the selection",
            "type": "Type into the current field",
            "print": "Send the print shortcut (Ctrl+P)",
            "close tab": "Close the current tab",
            "tab 9": "Switch to the last tab",
            "new line": "Insert a line break",
            "rename": "Start renaming the selection",
        }.get(command.value, command.value.capitalize())
    return (
        {
            "right": "Right click",
            "double": "Double click",
            "click": "Click",
            "move": "Move pointer",
            "scroll": "Scroll",
            "window": "Switch to window",
        }.get(command.kind, command.kind)
        + " "
        + command.value
    ).strip()


def caption(name):
    # Keep full strings in the plan and window selector for dispatch checks.
    return name if len(name) <= 64 else name[:38] + "…" + name[-25:]


class Desktop(QObject):
    display_guard = None
    arrived = Signal(object, str, object)
    typed_only = False
    destination = None
    recording_mic = None
    recording_language = None
    queued_mode = None
    follow_window = False

    def __init__(self, window, layout, label, button, row):
        from .mic_ui import DesktopMicrophone

        super().__init__(window)
        self.window = window
        self.mode = "ptt"
        self.active = None
        self.last_action = None
        self.last_digit = ""
        self.pending = None
        self.executing = None
        self.action_cancel = None
        self.asking = None
        self.checking = None
        self.assistant = None
        self.bar = None
        self.overlay = None
        self.markers = []
        self.lock = None
        self.painted = None
        self.ready = False
        self.monitor = QTimer(self)
        self.monitor.setInterval(45)
        self.monitor.timeout.connect(self.watch)
        self.arrived.connect(self.receive, Qt.ConnectionType.QueuedConnection)
        layout.addWidget(label("Control your whole desktop", "section"))
        layout.addWidget(
            label(
                "Speak in Hebrew or English. The same microphone is used for commands, tests and meetings.",
                "small",
                True,
            )
        )
        self.language = Combo()
        self.language.setAccessibleName("Desktop voice language")
        for name, code in (("English + Hebrew", ""), ("English", "en"), ("עברית", "he")):
            self.language.addItem(name, code)
        self.wake = Combo()
        self.wake.setAccessibleName("Wake word")
        for key, (en, he) in WAKE_NAMES.items():
            self.wake.addItem(f"{en}  ·  {he}", key)
        self.wake.setCurrentIndex(self.wake.findData(window.cfg.wake))
        self.wake.currentIndexChanged.connect(self.update_wake)
        layout.addLayout(row(*modes(self, self.switch), None, self.language))
        self.mic = DesktopMicrophone(self, layout, label, button, row)
        self.monitor_box = Combo()
        self.monitor_box.setAccessibleName("Starting display")
        self.monitor_box.setToolTip(
            "Nova numbers the primary screen first. Say “show screens” to see every display number."
        )
        self.preferred_display = None
        self.select_screens()
        self.monitor_box.currentIndexChanged.connect(self.remember_screen)
        app = QApplication.instance()
        app.screenAdded.connect(self.select_screens)
        app.screenRemoved.connect(self.select_screens)
        app.primaryScreenChanged.connect(self.select_screens)
        layout.addLayout(
            row(label("Wake", "label"), self.wake, None, label("Display", "label"), self.monitor_box)
        )
        self.instructions = label("", "note", True)
        layout.addWidget(self.instructions)
        self.typed = QLineEdit()
        self.typed.setMaxLength(512)
        self.typed.setAccessibleName("Type a desktop command")
        self.typed.setPlaceholderText("Or type a command, like “switch to Excel” or “פתח כרום”")
        self.typed.returnPressed.connect(self.start_typed)
        self.type_button = button("Preview", self.start_typed)
        layout.addLayout(row((self.typed, 1), self.type_button))
        self.typed.textChanged.connect(self.typed_changed)
        layout.addSpacing(4)
        self.drafts = Tick("Review mixed Hebrew and English drafts")
        self.drafts.setChecked(True)
        self.drafts.setToolTip(
            "Preserves familiar English terms in Hebrew. A draft requires spoken approval and never presses Enter."
        )
        self.replies = Replies(self, layout, label, row, button)
        layout.addWidget(self.drafts)
        self.sight = Tick("Find buttons by name using local screen reading")
        self.sight.setChecked(True)
        self.sight.setToolTip(
            "Reads Windows controls and, when needed, the visible part of your active window. Images stay on this PC."
        )
        layout.addWidget(self.sight)
        self.examples_button = button("Show command examples   ·   דוגמאות", self.toggle_examples, "quiet")
        self.examples_button.setCheckable(True)
        self.examples_button.setAccessibleName("Show command examples")
        self.options_button = button("More settings", self.toggle_options, "quiet")
        self.options_button.setCheckable(True)
        self.options_button.setAccessibleName("More settings for approvals, server and website")
        layout.addLayout(row(self.examples_button, self.options_button, None))
        self.options_summary = label("", "small", True)
        layout.addWidget(self.options_summary)
        self.examples = QWidget()
        examples = QVBoxLayout(self.examples)
        examples.setContentsMargins(0, 1, 0, 3)
        examples.setSpacing(9)
        self.example_phrases = [
            ("Start recording a new meeting", "תתחיל להקליט פגישה חדשה"),
            ("Open my Downloads folder", "תפתחי לי את תיקיית ההורדות"),
            ("Open Calculator   ·   Launch Notepad", "תפתח מחשבון   ·   תפתח פנקס רשימות"),
            ("Open display settings", "תפתחי את הגדרות התצוגה"),
            ("Make this page bigger", "תגדילי את הכתב בעמוד"),
            ("Click New Chat", "תלחצי על שיחה חדשה"),
            ("Open File Explorer   ·   New folder", "פתח סייר קבצים   ·   תיקייה חדשה"),
            ("Switch to Excel   ·   Next sheet", "עבור לאקסל   ·   גיליון הבא"),
            (
                "Switch to Claude   ·   Type review the changes",
                "עבור לקלוד   ·   כתוב תעשה code review לשינויים",
            ),
            ("Switch to OpenCode   ·   Show windows", "עבור לאופן קוד   ·   הצג חלונות"),
            ("Click Save   ·   Click Cancel", "תלחצי על שמור   ·   תלחצי על ביטול"),
            ("Show screens   ·   Move bar", "הצג מסכים   ·   הזז סרגל"),
            ("Switch to Chrome   ·   Switch to Word", "עבור לכרום   ·   עבור לוורד"),
            ("Find button Open  →  Click button Open", "מצא כפתור פתיחה  ←  לחץ על כפתור פתיחה"),
            ("New tab   ·   Next tab   ·   Address bar", "לשונית חדשה   ·   לשונית הבאה   ·   שורת הכתובת"),
            ("Open this page in Chrome", "פתח את הדף הזה בכרום"),
            ("Open Chrome   ·   Open my website", "פתח כרום   ·   פתח אתר בכרום"),
            ("Suggest show my files", "הצע הצג את הקבצים שלי"),
            ("Scroll down   ·   Dictate hello", "גלול למטה   ·   כתוב שלום"),
            ("Help   ·   Cancel   ·   Stop", "עזרה   ·   בטל   ·   עצור"),
        ]
        self.example_note = label("", "label", True)
        examples.addWidget(self.example_note)
        self.example_rows = []
        for _ in self.example_phrases:
            en, he = label("", "small", True), label("", "small", True)
            self.example_rows.append((en, he))
            examples.addLayout(row((en, 1), (he, 1)))
        layout.addWidget(self.examples)
        self.examples.hide()
        self.options = QWidget()
        options = QVBoxLayout(self.options)
        options.setContentsMargins(0, 2, 0, 2)
        options.setSpacing(10)
        layout.addWidget(self.options)
        self.options.hide()
        options.addSpacing(4)
        options.addWidget(label("Approvals and server access", "section"))
        self.instant = Tick("Skip spoken approval for direct window switches only")
        self.instant.setToolTip(
            "Includes named and numbered windows and “switch windows”. Model suggestions and clicks always need approval."
        )
        self.model = Tick("Send “ask” or “שאל” requests to my server")
        self.model.setToolTip(
            "One generated warm-up request, then the words after the prefix. No screenshots or audio."
        )
        self.instant_tabs = Tick("Open and switch browser tabs without spoken approval")
        self.instant_tabs.setToolTip(
            "Also selects the address bar. Closing, reloading or restoring a tab still requires approval. Model suggestions always need approval."
        )
        self.fast_scroll = Tick("Fast scroll · act after a short pause")
        self.fast_scroll.setToolTip(
            "For short hands-free scroll commands. A pause of 72 ms can trigger the scroll before you correct it. Leave off for conversation."
        )
        self.quiet_mic = Tick("Boost a quiet microphone in hands-free mode")
        self.quiet_mic.setToolTip(
            "Try this if Nova misses soft speech in a quiet room. Leave it off if normal speech works. Check each name and word before approving."
        )
        options.addWidget(self.quiet_mic)
        options.addWidget(self.fast_scroll)
        options.addWidget(self.instant)
        options.addWidget(self.instant_tabs)
        options.addWidget(self.model)
        options.addWidget(
            label(
                "Say the name of a visible button. Check the highlighted target before approving. Ctrl+Alt+F10 stops Nova.",
                "small",
                True,
            )
        )
        from .launch import saved_site

        self.site = QLineEdit()
        self.site.setAccessibleName("Default Chrome website")
        self.site.setPlaceholderText("https://intranet.example")
        self.site.setText(saved_site())
        self.site.setMaxLength(512)
        self.save_site = button("Save", lambda: self.website(False))
        self.forget_site = button("Forget", lambda: self.website(True), "quiet")
        options.addWidget(label("“Open my website” in Chrome", "section"))
        options.addLayout(row((self.site, 1), self.save_site, self.forget_site))
        self.site_note = label(
            "Optional. Stored as plain text in your Windows profile. Chrome can use the network.", "small", True
        )
        options.addWidget(self.site_note)
        for check in (self.instant, self.instant_tabs, self.fast_scroll, self.quiet_mic, self.model):
            check.toggled.connect(self.summarize_options)
        self.summarize_options()
        self.state = label("Microphone off", "label", True)

        layout.addStretch(1)
        self.start_button = button("Start desktop voice", self.begin, "primary")
        self.return_button = button("Hide panel", window.hide)
        self.return_button.hide()
        layout.pin(
            row(
                (self.state, 1),
                self.return_button,
                button("View timings", lambda: window.tabs.setCurrentIndex(window.bench_index), "quiet"),
                self.start_button,
            )
        )
        self.instructions_text()

    def summarize_options(self):
        quick = []
        if self.instant.isChecked():
            quick.append("window switches")
        if self.instant_tabs.isChecked():
            quick.append("new tabs, tab switches and the address bar")
        line = "Scrolling and pointer movement skip approval. Clicks always ask."
        if quick:
            line = "No approval for scrolling, movement, " + " and ".join(quick) + "."
        if self.fast_scroll.isChecked():
            line += " Fast scroll can act before a correction."
        if self.quiet_mic.isChecked():
            line += " Quiet microphone boost is on for hands-free use."
        if self.model.isChecked():
            line += " “Ask” sends text to your server."
        self.options_summary.setText(line)
        self.options_summary.setAccessibleDescription(line)

    def toggle_options(self, expanded):
        from .ui import reveal

        if expanded and self.examples_button.isChecked():
            self.examples_button.click()
        self.options.setVisible(expanded)
        self.options_button.setText("Hide settings" if expanded else "More settings")
        self.options_button.setAccessibleName(
            ("Hide" if expanded else "More") + " settings for approvals, server and website"
        )
        if expanded:
            reveal(self.options)

    def toggle_examples(self, expanded):
        from .ui import reveal

        if expanded and self.options_button.isChecked():
            self.options_button.click()
        self.examples.setVisible(expanded)
        if expanded:
            reveal(self.examples)
        self.examples_button.setText(("Hide" if expanded else "Show") + " command examples   ·   דוגמאות")
        self.examples_button.setAccessibleName("Hide command examples" if expanded else "Show command examples")

    def website(self, forget):
        from .launch import save_site, voice_url

        try:
            url = "" if forget else voice_url(self.site.text().strip())
            save_site(url)
            self.site.setText(url)
            self.site_note.setText(
                "Shortcut removed." if forget else "Saved on this PC. Say “open my website” or “פתח אתר בכרום”."
            )
        except UserError as exc:
            self.site_note.setText(str(exc) + " Saved shortcut unchanged.")

    def remember_screen(self, index):
        if index >= 0:
            self.preferred_display = self.monitor_box.itemData(index)

    def select_screens(self, *_):
        selected = self.preferred_display or self.monitor_box.currentData()
        before = self.monitor_box.blockSignals(True)
        self.monitor_box.clear()
        for number, screen in enumerate(displays(), 1):
            title = f"{number}  ·  Primary" if number == 1 else f"Display {number}"
            g = screen.geometry()
            self.monitor_box.addItem(title, f"{screen.name()}@{g.x()},{g.y()}")
            self.monitor_box.setItemData(
                number - 1,
                f"{screen.name()}    {g.width()} × {g.height()}   ·   {screen.devicePixelRatio():.0%}",
                Qt.ItemDataRole.ToolTipRole,
            )
        chosen = self.monitor_box.findData(selected)
        if chosen >= 0:
            self.monitor_box.setCurrentIndex(chosen)
        self.monitor_box.blockSignals(before)
        if selected is None:
            self.remember_screen(self.monitor_box.currentIndex())
        if self.active and not self.active.stop.is_set():
            self.stop(issue="Displays changed. Check the display selection and start listening again.")

    def clear_markers(self):
        for item in self.markers:
            item.hide()
            item.deleteLater()
        self.markers.clear()

    @property
    def words(self):
        return WAKE_NAMES[self.wake.currentData()]

    def update_wake(self):
        self.instructions_text()
        self.window.cfg = replace(self.window.cfg, wake=self.wake.currentData())
        try:
            if self.window.can_save_preferences:
                settings.save(self.window.cfg)
        except UserError as exc:
            self.state.setText(f"{exc} This change lasts only for this session.")

    def example(self, text):
        """Format each step in the same mode as the listener."""
        if self.mode != "hands" or self.typed_only:
            return text
        en, he = self.words
        return re.sub(
            r"(^|[·|→←]\s*)([^·|→←]+)",
            lambda m: m[1] + (he if "א" <= m[2].lstrip()[0] <= "ת" else en) + ", " + m[2],
            text,
        )

    def help_examples(self):
        return [self.example(part.strip()) for line in HELP for part in line.split("|")]

    def instructions_text(self):
        en, he = self.words
        self.example_note.setText(
            "Say one command at a time. Wait for Nova before the next step.   ·   פקודה אחת בכל פעם"
            if self.mode == "hands"
            else "Hold F8 for each command, then release.   ·   לחצו על F8 לכל פקודה בנפרד"
        )
        for pair, widgets in zip(self.example_phrases, self.example_rows, strict=True):
            for line, widget in zip(pair, widgets, strict=True):
                widget.setText(self.example(line))
        text = (
            f"Say “{en}, click Save”. Check the marker. For code 7, say “{en}, confirm seven”.\n"
            f"\u2067אמרו ״{he}, תלחצי על שמור״. בדקו את הסימון. אם הקוד הוא 7, אמרו ״{he}, אשר שבע״.\u2069"
            if self.mode == "hands"
            else "Hold F8, say “click Save” and release. Check the marker. For code 7, hold F8 and say “confirm seven”.\n\u2067לחצו על F8, אמרו ״תלחצי על שמור״ ושחררו. אם הקוד הוא 7, לחצו שוב ואמרו ״אשר שבע״.\u2069"
        )
        self.instructions.setText(text)

    def sync(self):
        idle = self.window.job is None
        self.wake.setEnabled(idle and self.mode == "hands")
        self.replies.sync(idle)
        for control in (
            self.language,
            self.instant,
            self.monitor_box,
            self.sight,
            self.instant_tabs,
            self.fast_scroll,
            self.quiet_mic,
            self.drafts,
            self.site,
            self.save_site,
            self.forget_site,
        ):
            control.setEnabled(idle)
        self.model.setEnabled(idle and bool(self.window.cfg.url))
        if idle and not self.window.cfg.url:
            self.model.setChecked(False)
        self.start_button.setEnabled(idle or self.active is not None)
        self.start_button.setText(
            ("End preview" if self.typed_only else "Stop listening") if self.active else "Start listening"
        )
        self.typed_changed()
        for btn in self.mode_buttons.values():
            btn.setEnabled(idle or bool(self.active and self.ready and not self.typed_only))
        self.return_button.setVisible(bool(self.active and self.ready))

    def typed_changed(self, *_):
        available = self.window.job is None or bool(
            self.typed_only
            and self.ready
            and not (self.pending or self.executing or self.asking or self.checking)
        )
        self.typed.setEnabled(available)
        self.type_button.setEnabled(available and bool(self.typed.text().strip()))

    def start_typed(self):
        from . import voice_win
        from .listener import Heard
        from .timings import Timeline
        from .voice_commands import parse as command

        if not self.type_button.isEnabled():
            return
        if self.window.job and not (self.active and self.typed_only and self.ready):
            return
        text = self.typed.text().strip()
        cmd = command(text, word=self.wake.currentData())
        if not cmd or cmd.kind in ("confirm", "cancel", "stop"):
            self.state.setText("Try “click Save”, “switch to Word” or “type Hello”.")
            return
        if cmd.kind == "ask":
            w = self.window
            if not (self.model.isChecked() and w.cfg.url):
                self.state.setText("To use “ask”, set up Connection and allow model requests below.")
                return
            if not w.approve_request(
                "Ask your model?",
                "Send this request?",
                f"Only this text and a generated warm-up go to {parse(w.cfg).url}.\n\n{cmd.value}",
                "Send request",
            ):
                return
        if not self.active:
            self.start(voice_win, listener=None)
        if not (self.typed_only and self.ready and self.active):
            return
        session = self.active
        self.invalidate_audio()
        generation = session.setting[1]
        if cmd.kind == "ask" and not self.assistant:
            w = self.window
            self.assistant = Assistant(w.cfg, w.key, self.report, w.bench.feed)
        self.window.hide()
        self.message("Checking the desktop…")
        meter = Timeline("typed", "route", self.window.bench.feed)

        def submit():
            if (
                session is not self.active
                or not self.ready
                or session.stop.is_set()
                or generation != session.setting[1]
            ):
                meter.finish("stopped")
                return
            origin = self.win.stamp()
            if self.window.isVisible() or origin[0] == int(self.window.winId()):
                self.message("Switch to the window you want, then try again.")
                meter.finish("failed")
                return
            self.receive(session, "heard", Heard(cmd, origin, meter, True, generation))

        # Let Windows restore the previous foreground window before observing it.
        QTimer.singleShot(35, submit)

    def mouse_approval_ready(self):
        p = self.pending
        now = time.perf_counter()
        return bool(
            self.active
            and self.ready
            and p
            and not p.meter.active
            and p.meter.outcome == "proposal"
            and not self.active.stop.is_set()
            and self.replies.stop is None
            and max(p.mouse_ready, getattr(self.active, "listen_after", 0)) <= now < p.expires
        )

    def confirm_typed(self):
        from .listener import Heard
        from .timings import Timeline
        from .voice_commands import Command

        p = self.pending
        if not self.mouse_approval_ready():
            return
        origin = self.win.stamp()
        # Reaching the non-activating Run button moves the mouse. Preserve the
        # proposed point and its identity while requiring unchanged keyboard focus.
        panel = self.window.isVisible() and not self.window.isMinimized()
        if origin[:2] != p.plan.origin[:2] or (
            panel and (self.typed_only or origin[0] == int(self.window.winId()))
        ):
            self.discard()
            self.paint()
            self.message("Focus changed. Nothing was sent. Preview again.")
            return
        if p.plan.origin != origin:
            p.plan = replace(p.plan, origin=origin)
        self.bar.approve.hide()
        meter = Timeline("typed", "check", self.window.bench.feed)
        self.receive(
            self.active,
            "heard",
            Heard(Command("confirm", p.digit), origin, meter, True, self.active.setting[1]),
        )

    def begin(self):
        if self.active:
            return self.stop()
        if self.window.job is not None:
            return
        panel = self.window.meetings.mic
        if not panel.available:
            self.state.setText("Choose a microphone or click Refresh. You can still type.")
            return
        selected = panel.selected
        cfg = self.window.cfg
        share = (
            f"Nova sends one generated “scroll up” warm-up request, then the words following “ask” / “שאל” to {parse(cfg).url}. No desktop images or audio are sent."
            if self.model.isChecked()
            else "Nova processes all speech here. No inference server is used."
        )
        if self.drafts.isChecked():
            share += " Mixed Hebrew requests can appear on the voice bar as drafts. Check spelling and target before approving. Typing never includes Enter."
        if self.sight.isChecked():
            share += " For button requests, Nova reads Windows control names and may analyze visible pixels inside the active window on this PC."
        share += " “Suggest” runs locally. Approved website commands open Chrome, which can use the network."
        if self.quiet_mic.isChecked():
            share += " Nova can pick up softer voices in hands-free mode. Check each word before approving."
        immediate = ""
        if self.fast_scroll.isChecked():
            immediate += "Fast scroll can act before a correction, even after a pause of 72 ms. "
        if self.instant.isChecked():
            immediate += "Direct window switches also run immediately. "
        if self.instant_tabs.isChecked():
            immediate += (
                "New tab, switching tabs and selecting the address bar also run immediately in a browser. "
            )
        en, he = self.words
        mic = (
            f"The microphone listens for “{en}” or “{he}”. "
            if self.mode == "hands"
            else "Audio outside a held F8 is discarded. "
        )
        if not self.window.approve_request(
            "Start desktop voice?",
            "Control the whole desktop",
            f"Microphone   {selected.label}\n\n"
            + mic
            + "The microphone stays open while active. You can switch modes on the voice bar.\n\n"
            "This controls your whole unlocked desktop. Movement and scrolling skip approval. "
            + immediate
            + "Check each approval before speaking its digit. Keep private or sensitive windows closed. "
            "Press Ctrl+Alt+F10 to stop.\n\n" + share,
            "Start voice",
        ):
            return
        if not panel.available or panel.selected != selected:
            self.state.setText("The microphone changed. Check it and start again.")
            return
        from . import voice_win

        self.start(voice_win)

    def start(self, win, listener=listen):
        w = self.window
        self.win = win
        self.typed_only = listener is None
        self.destination = self.queued_mode = None
        self.follow_window = False
        session = Session((self.mode, 0), self.wake.currentData())
        session.microphone = w.meetings.mic.selected if listener else None
        session.speaking_enabled = listener is listen
        session.interrupt_playback = listener is listen
        session.drafts = not self.typed_only and self.drafts.isChecked()
        session.fast_scroll = self.fast_scroll.isChecked()
        session.quiet_mic = self.quiet_mic.isChecked()
        if session.drafts:
            from .vocabulary import read_terms

            try:
                session.terms = read_terms()
            except UserError as exc:
                self.state.setText(str(exc))
                return
        self.active = session
        self.alert = ""
        self.done = self.typed_only
        self.remembered = {}
        self.quick = self.instant.isChecked()
        self.local_sight = self.sight.isChecked()
        self.quick_tabs = self.instant_tabs.isChecked()
        self.language_code = self.language.currentData()
        self.ready = False
        self.grid = None
        self.history = []
        self.windows = []
        self.items = []
        self.pending = None
        self.executing = None
        self.action_cancel = None
        self.asking = None
        self.painted = None
        self.press = False

        def publish(kind, value):
            # A local lookup may complete after the owning window has already closed.
            critical = kind in ("closed", "ran") or (
                kind == "heard" and value.command and value.command.kind in ("stop", "cancel")
            )
            if not critical and (session.stop.is_set() or self.active is not session):
                return
            try:
                self.arrived.emit(session, kind, value)
            except RuntimeError:
                if self.active is session and not session.stop.is_set():
                    raise

        self.report = publish
        try:
            self.lock = win.lock()
            self.topology = layout_stamp()
            self.screen = displays()[max(0, self.monitor_box.currentIndex())]
            self.area = win.screen_rect(self.screen)
            self.bar = Bar(self)
            if hasattr(win, "desktop_guard"):
                self.display_guard = win.desktop_guard(int(self.bar.winId()), self.topology)
            self.bar.mode_buttons[self.mode].setChecked(True)
            if self.typed_only:
                for btn in self.bar.mode_buttons.values():
                    btn.hide()
                self.bar.mic.setText("Mic off")
            self.bar.keys(not self.typed_only and self.mode == "ptt")
            self.overlay = Display()
            if self.model.isChecked() and not self.typed_only:
                self.assistant = Assistant(w.cfg, w.key, self.report, w.bench.feed)
            w.source_index = w.desktop_index
            w.job = "desktop"
            w.stop = session.stop
            if self.typed_only:
                self.ready = True
                self.state.setText("Typed control   ·   Microphone off")
                w.footer.setText("Desktop preview active   ·   Stop with Ctrl+Alt+F10")
                w.sync()
                self.monitor.start()
                return
            self.state.setText("Preparing streaming speech on this PC…")
            w.footer.setText("Warming up speech recognition…")
            w.sync()
            self.monitor.start()
        except Exception as exc:
            self.end(str(exc) if isinstance(exc, UserError) else "Could not start the Windows voice bar.")
            return
        notify = self.report
        lang = self.language_code
        check_meeting_input = w.meetings.mic.prepare_voice()

        def worker():
            issue = ""
            try:
                if check_meeting_input is not None:
                    check_meeting_input()
                    if session.stop.is_set():
                        return
                listener(session, lang, notify, w.bench.feed, win)
            except UserError as exc:
                issue = str(exc)
            except Exception as exc:
                issue = f"Speech failed to start ({type(exc).__name__}). Run Offline check."
            finally:
                notify("closed", issue)

        threading.Thread(target=worker, daemon=True).start()

    def switch(self, mode):
        if mode not in ("hands", "ptt") or self.typed_only:
            return
        if self.active:
            if mode == self.mode:
                self.queued_mode = None
                return
            if self.executing and self.ready:
                self.queued_mode = mode
                self.message("Finishing this action before switching microphone mode.")
            if not self.ready or self.executing:
                self.mode_buttons[self.mode].setChecked(True)
                self.bar.mode_buttons[self.mode].setChecked(True)
                return
            try:
                self.bar.keys(mode == "ptt")
            except UserError as exc:
                self.discard()
                self.paint()
                self.active.setting = (self.mode, self.active.setting[1] + 1)
                self.mode_buttons[self.mode].setChecked(True)
                self.bar.mode_buttons[self.mode].setChecked(True)
                self.message(str(exc))
                return
            self.discard()
            self.active.setting = (mode, self.active.setting[1] + 1)
            self.bar.mode_buttons[mode].setChecked(True)
        self.mode = mode
        self.wake.setEnabled(not self.active and mode == "hands")
        self.instructions_text()
        self.mode_buttons[mode].setChecked(True)
        if self.active:
            self.paint()
            self.message(self.hint())
            self.indicator()

    def panel(self):
        if self.window.isVisible():
            self.window.hide()
        else:
            self.window.tabs.setCurrentIndex(self.window.desktop_index)
            self.window.showNormal()
            self.window.raise_()
            if self.typed_only:
                self.typed.setFocus()
                self.typed.selectAll()

    def dock(self):
        self.bar.bottom = not self.bar.bottom
        self.message(self.bar.status.text(), self.bar.status.after)

    def invalidate_audio(self):
        if self.active:
            self.active.setting = (self.mode, self.active.setting[1] + 1)

    def cancel_message(self):
        self.invalidate_audio()
        message = "Cancelled. " + self.hint()
        if self.action_cancel:
            self.action_cancel.set()
            self.last_action = None
            if self.executing and self.executing.meter.outcome in {
                "sent",
                "switch",
                "pointer",
                "minimized",
                "launch",
            }:
                message = "Already sent. Check the active app."
            else:
                message = "Stopping. Check the app for any input already sent."
        self.discard()
        return message

    def cancel_pending(self):
        message = self.cancel_message()
        self.paint()
        self.message(message)

    def discard(self):
        if self.replies.stop is not None:
            self.replies.cancel()
        if self.checking:
            self.checking.meter.finish("stopped")
            self.checking = None
        self.clear_markers()
        self.pending = None
        if self.asking:
            if self.assistant and self.asking.command.kind == "ask":
                self.assistant.cancel.set()
            self.asking.meter.finish("stopped")
            self.asking = None
        if self.painted and self.painted.active:
            self.painted.finish("stopped")
        self.painted = None

    def stop(self, *_, issue="", destination=None):
        if not self.active:
            return
        # A second stop while the microphone drains cancels any pending handoff.
        self.destination = destination
        self.record_by = time.perf_counter() + 5 if destination == "record" else 0
        self.queued_mode = None
        if issue:
            self.alert = issue
        self.active.stop.set()
        self.replies.cancel()
        if self.action_cancel:
            self.action_cancel.set()
        self.ready = False
        self.discard()
        if self.assistant:
            self.assistant.stop()
        if self.overlay:
            self.overlay.hide()
        if self.bar:
            # Keep the emergency stop registered until capture and speech have drained.
            self.bar.hide()
        self.state.setText("Stopping desktop control…")
        self.window.footer.setText("Stopping desktop control…")
        self.window.showNormal()
        self.start_button.setEnabled(False)
        self.finish_if_ready()

    def finish_if_ready(self):
        if (
            self.active
            and self.done
            and self.replies.stop is None
            and not self.executing
            and (not self.assistant or self.assistant.finish.is_set())
        ):
            self.end(self.alert)

    def emergency_held(self):
        return all(self.win.held(v) for v in (17, 18, 121))

    def end(self, issue):
        self.monitor.stop()
        if self.destination and self.emergency_held():
            self.destination = None
        self.clear_markers()
        self.active = None
        if self.display_guard:
            self.display_guard.close()
            self.display_guard = None
        self.assistant = None
        self.ready = False
        if self.bar:
            self.bar.release()
            self.bar.hide()
            self.bar.deleteLater()
            self.bar = None
        if self.overlay:
            self.overlay.hide()
            self.overlay.deleteLater()
            self.overlay = None
        if self.lock:
            self.win.close(self.lock)
            self.lock = None
        self.typed_only = False
        self.window.job = None
        self.state.setText(issue or "Microphone off")
        self.window.footer.setText(issue or "Desktop control stopped")
        self.window.sync()
        self.window.showNormal()
        destination, self.destination = self.destination, None
        if self.window.pending_close:
            self.window.close()
        elif destination and not issue:
            if destination == "record":
                mic = self.window.meetings.mic
                if time.perf_counter() >= self.record_by or self.emergency_held():
                    self.window.footer.setText("Recording was cancelled or approval expired. Ask again.")
                elif self.recording_language != self.window.meetings.mode.currentData():
                    self.window.footer.setText("Transcript language changed. Review Meetings and ask again.")
                elif not mic.available or self.recording_mic != mic.selected:
                    self.window.footer.setText("Microphone changed. Review the microphone and ask again.")
                else:
                    self.window.meetings.start_from_voice(
                        self.wake.currentData(), microphone=self.recording_mic
                    )
                self.recording_mic = self.recording_language = None
            elif destination == "manual_record":
                meetings = self.window.meetings
                # A typed preview may be the first visit. Let the Meetings
                # tab discover devices before presenting the consent dialog.
                meetings.handoff = meetings.mic.available
                try:
                    self.window.tabs.setCurrentIndex(self.window.meeting_index)
                finally:
                    meetings.handoff = False
                if meetings.mic.available:
                    meetings.start_recording()
                else:
                    meetings.message("Check the microphone, then choose Record meeting.")
            elif destination in ("connection", "meeting", "check"):
                self.window.tabs.setCurrentIndex(getattr(self.window, destination + "_index"))

    def indicator(self):
        pressed = self.mode == "ptt" and self.win.held(119)
        self.press = pressed
        label = "● Listening" if self.mode == "hands" else ("● Recording" if pressed else "Hold F8")
        if self.replies.stop is not None:
            label = "Speaking · Stop only" if self.mode == "hands" else "Speaking · mic paused"
        elif (
            time.perf_counter() < getattr(self.active, "listen_after", 0)
            # The initial proposal message precedes the spoken prompt. Never
            # flash "Waiting for approval" before that message has painted.
            or (self.pending and self.pending.meter.active)
            or (
                hasattr(self.active, "ready_generation")
                and self.active.ready_generation != self.active.setting[1]
            )
        ):
            label = "Mic paused · resuming…"
        elif pressed and getattr(self.active, "needs_release", False):
            label = "Release F8, then press again"
        elif self.pending:
            label = "Waiting for approval" if self.mode == "hands" else "Hold F8 to approve"
        if getattr(self.active, "speech_failed", False):
            label += "\nSpeech off · read screen"
        self.bar.mic.setText(label)
        self.state.setText(label + "   ·   Ctrl+Alt+F10 stops desktop control")

    def check_display(self):
        try:
            if self.display_guard:
                self.display_guard.check()
            if self.screen not in QApplication.screens() or layout_stamp() != self.topology:
                raise UserError(DISPLAY)
        except UserError as exc:
            self.stop(issue=str(exc))
            return False
        return True

    def watch(self):
        if not self.active:
            return
        if self.emergency_held() and (not self.active.stop.is_set() or self.destination):
            self.stop()
            return
        if self.active.stop.is_set():
            self.finish_if_ready()
            return
        if not self.check_display() or not self.ready:
            return
        # Only playback and its fixed echo guard pause the countdown. Speech
        # in the interrupt monitor cannot extend an approval indefinitely.
        paused = self.replies.stop is not None or time.perf_counter() < getattr(self.active, "listen_after", 0)
        if not self.typed_only:
            self.indicator()
        if self.pending:
            self.bar.approve.setEnabled(self.mouse_approval_ready())
            if paused or self.pending.meter.active:
                return
            left = math.ceil(self.pending.expires - time.perf_counter())
            if left <= 0:
                self.discard()
                self.paint()
                self.message(
                    "Approval expired. Nothing was sent. Repeat the command.\nפג תוקף האישור. לא בוצעה פעולה."
                )
            elif left != self.pending.remaining and not self.pending.meter.active:
                self.pending.remaining = left
                self.message(self.approval_text(self.pending))

    def hint(self):
        if self.typed_only:
            return "Choose Panel for another command, or Stop to finish."
        if self.mode == "ptt":
            return "Hold F8 and say “help” or “עזרה”.  ·  Ctrl+Alt+F10 stops."
        en, he = self.words
        return f"Say “{en}, help” or “{he}, עזרה”.  ·  Ctrl+Alt+F10 stops."

    def message(self, text, painted=None):
        self.bar.reject.setVisible(bool(self.pending or self.asking or self.checking or self.executing))
        approving = bool(self.pending)
        self.bar.approve.setVisible(approving)
        self.bar.approve.setText(
            "Record"
            if approving and self.pending.plan.command.kind == "record"
            else "Run"
            if self.typed_only
            else "Approve"
        )
        self.bar.approve.setEnabled(self.mouse_approval_ready())
        self.bar.panel.setVisible(not approving)
        self.bar.end_button.setText("Stop" if self.typed_only else "Stop voice")
        for button in self.bar.mode_buttons.values():
            button.setVisible(not approving and not self.typed_only)
        if self.typed_only:
            self.typed_changed()
        elif self.active and self.ready:
            self.indicator()
        self.bar.show_message(self.screen, text, painted)

    def paint(self, painted=None):
        point = self.pending.plan.point if self.pending else None
        self.overlay.draw(self.screen, self.area, self.grid, point, self.items, painted)
        self.bar.raise_()

    def feedback(self, meter, text, *, overlay=False, proposal=False):
        if self.painted and self.painted.active:
            self.painted.finish("stopped")
        self.painted = meter
        if not meter.profile.endswith(("_ask", "_local", "_label")):
            meter.profile += "_prompt"
        meter.enter("paint")

        def shown():
            meter.finish("proposal" if proposal else "overlay" if overlay else "feedback")
            if self.painted is meter:
                self.painted = None
            if proposal and self.pending and self.pending.meter is meter and hasattr(self.bar, "approve"):
                # A voice prompt may occupy the space under a pointer headed for a mode switch.
                self.pending.mouse_ready = time.perf_counter() + (0 if self.typed_only else 0.7)
                self.bar.approve.setEnabled(self.mouse_approval_ready())

        self.paint(shown if overlay else None)
        self.message(text, None if overlay else shown)

    def receive(self, session, kind, value):
        if session is not self.active:
            return
        if kind == "closed":
            self.done = True
            if session.stop.is_set() and not value:
                self.finish_if_ready()
            else:
                self.stop(issue=value)
            return
        if kind == "ran":
            heard, issue = value
            cancelled = self.action_cancel and self.action_cancel.is_set()
            self.executing = None
            self.action_cancel = None
            if session.stop.is_set():
                self.finish_if_ready()
            elif cancelled:
                self.last_action = None
                self.bar.reject.hide()
            else:
                # Windows can accept a shortcut before it moves the window.
                # Resolve its display again when the user asks for the overlay.
                self.follow_window = not issue and self.last_action in (
                    Command("key", "switch windows"),
                    Command("key", "move window left"),
                    Command("key", "move window right"),
                )
                if (
                    not issue
                    and (heard.meter.outcome == "switch" or self.follow_window)
                    and hasattr(self.win, "monitor_point")
                ):
                    point = self.win.monitor_point(self.win.front())
                    if point is not None:
                        try:
                            self.display_point(point)
                        except UserError:
                            self.stop(issue="Display layout changed. Start listening again.")
                            return
                self.paint()
                status = (
                    "Launch requested. Check the app. " if heard.meter.outcome == "launch" else "Input sent. "
                )
                self.message(issue or status + self.hint())
                if self.last_action:
                    self.replies.say(
                        ("blocked" if issue else phrase(self.last_action, before=False),),
                        text=heard.text,
                        action=not bool(issue),
                    )
                self.last_action = None
            if session is self.active and self.ready and self.queued_mode:
                mode, self.queued_mode = self.queued_mode, None
                self.switch(mode)
            return
        if session.stop.is_set():
            if kind == "heard":
                value.meter.finish("stopped")
                if self.destination and value.command and value.command.kind in ("stop", "cancel"):
                    self.stop()
            if kind in ("proposal", "field"):
                value[0].meter.finish("stopped")
            return
        if kind == "ready":
            if not self.check_display():
                return
            self.ready = True
            self.window.hide()
            self.indicator()
            self.window.sync()
            self.window.footer.setText(f"Desktop voice active   ·   Speech ready in {value / 1000:.2f} s")
            self.message(self.hint())
            return
        if kind == "declined":
            # An unwoken “no” can dismiss a pending review. Never turn it
            # into desktop input, interrupt an unrelated app or wake Nova.
            value.meter.finish("stopped")
            if (
                value.generation == session.setting[1]
                and self.ready
                and (self.pending or self.asking or self.checking)
            ):
                self.cancel_pending()
            return
        if kind == "capture_lost":
            generation, warning = value
            if generation != session.setting[1] or not self.ready or self.typed_only:
                return
            if self.pending or self.asking or self.checking:
                # A missing frame could have been a refusal. Revoke both the
                # current challenge and any permission already in the queue.
                self.cancel_message()
                self.paint()
                self.message("Approval cancelled. " + warning + "\nהאישור בוטל. חזרו על הפקודה המקורית.")
            elif not self.executing and not (self.painted and self.painted.active):
                self.message(warning)
            return
        if kind == "warning":
            if self.pending and not self.typed_only:
                # Keep the same code, expiry, target and approval paint. A
                # missed response never starts a new confirmation window.
                self.pending.repeat = True
                if not self.pending.meter.active:
                    self.message(self.approval_text(self.pending))
            elif not self.executing and not (self.painted and self.painted.active):
                self.message(value)
            return
        if kind not in ("heard", "proposal", "field"):
            return
        heard = value if kind == "heard" else value[0]
        meter = heard.meter
        try:
            if kind == "heard" and heard.command and heard.command.kind == "stop":
                self.route(heard)
                return
            if (
                kind == "heard"
                and heard.command.kind != "cancel"
                and (
                    (heard.began if heard.began is not None else meter.start)
                    < getattr(session, "listen_after", 0)
                )
            ):
                meter.finish("stopped")
                return
            if heard.generation != session.setting[1] or not self.ready:
                meter.finish("stopped")
                return
            if kind == "heard" and heard.command.kind != "cancel" and time.perf_counter() - meter.start > 2:
                meter.finish("late")
                self.discard()
                self.paint()
                self.message("That command arrived too late. Please repeat it.")
                return
            if self.display_guard and not self.check_display():
                meter.finish("stopped")
                return
            if kind == "field":
                if self.checking is not heard:
                    meter.finish("stopped")
                    return
                self.checking = None
                _, plan, issue = value
                if issue:
                    raise UserError(issue)
                if layout_stamp() != self.topology or not same_target(
                    plan.command, self.win.stamp(), plan.origin
                ):
                    raise UserError("Focus changed. Repeat the command.")
                if plan.command.kind in ("label", "locate"):
                    meter.enter("check")
                    self.display_point(plan.point)
                self.request_approval(heard, plan, False)
            elif kind == "proposal":
                if self.asking is not heard:
                    meter.finish("stopped")
                    return
                self.asking = None
                _, cmd, issue = value
                if issue:
                    raise UserError(issue)
                meter.enter("check")
                self.prepare(heard, cmd, from_model=True)
            else:
                self.route(heard)
        except Exception as exc:
            meter.finish("failed")
            self.discard()
            self.paint()
            self.message(
                str(exc)
                if isinstance(exc, UserError)
                else f"Could not use that command ({type(exc).__name__})."
            )

    def route(self, heard):
        cmd, meter = heard.command, heard.meter
        if cmd.kind == "stop":
            meter.finish("stopped")
            self.stop()
            return
        if self.pending and (getattr(heard, "implicit", False) or cmd == Command("key", "undo")):
            # "בטל את הפעולה" while a prompt is open must cancel the
            # proposal. Never reinterpret a response as a fresh draft.
            cmd = Command("cancel")
        if cmd.kind == "cancel":
            interrupted = self.action_cancel is not None
            self.feedback(meter, self.cancel_message())
            if not interrupted:
                self.replies.say(("cancel",), text=heard.text, action=True)
            return
        if self.executing:
            meter.finish("stopped")
            return
        if layout_stamp() != self.topology:
            self.stop(issue="The display layout changed. Start listening again.")
            meter.finish("stopped")
            return
        if cmd.kind == "confirm":
            meter.enter("check")
            p = self.pending
            self.pending = None
            if (
                not p
                or cmd.value != p.digit
                or time.perf_counter() > p.expires
                or p.meter.active
                or p.meter.outcome != "proposal"
                or (heard.began if heard.began is not None else meter.start) < p.meter.at
            ):
                raise UserError(
                    "Approval cancelled. Repeat the original command.\nהאישור בוטל. חזרו על הפקודה המקורית."
                )
            if self.win.screen_rect(self.screen) != p.screen or not same_target(
                p.plan.command, heard.origin, p.plan.origin
            ):
                raise UserError("Target changed. Repeat the original command.")
            if getattr(p.plan, "point_bounds", None):
                if self.overlay.painted_cross != p.plan.point:
                    raise UserError("The marker was not painted. Repeat the command.")
                self.display_guard.marker(int(self.overlay.winId()), p.plan.point)
            meter.connect(p.meter.result())
            if p.plan.command.kind == "record":
                mic = self.window.meetings.mic
                if not mic.available or mic.selected != p.plan.microphone:
                    raise UserError("Microphone changed. Ask again before recording.")
                if p.plan.language != self.window.meetings.mode.currentData():
                    raise UserError("Transcript language changed. Ask again before recording.")
                if blocker := self.window.meetings.voice_blocker():
                    raise UserError(blocker)
                meter.finish("feedback")
                self.recording_language = p.plan.language
                self.recording_mic = p.plan.microphone
                self.stop(destination="record")
                return
            if p.plan.command.kind == "bind":
                self.win.guard(p.plan, self.active.stop)
                name = p.plan.command.value
                if name not in BINDABLE or self.win.identify(p.plan.origin[0]) != p.plan.target:
                    raise UserError("Check the foreground window and try again.")
                self.remembered[name] = p.plan.target
                self.feedback(meter, "Remembered for this voice session   ·   " + APPLICATIONS[name][0])
                return
            self.execute(heard, p.plan)
            return
        if self.pending and cmd.kind == "dock":
            self.dock()
            meter.finish("feedback")
            return
        if self.asking:
            raise UserError("Model request cancelled. Repeat your new command.")
        self.discard()
        if cmd.kind == "voice_mode":
            if self.typed_only:
                raise UserError("End preview, then choose Start listening first.")
            meter.enter("check")
            self.switch(cmd.value)
            self.feedback(meter, self.hint())
            return
        if cmd.kind == "record":
            if self.typed_only:
                self.window.footer.setText("Opening Meetings…")
                meter.finish("feedback")
                self.stop(destination="manual_record")
                return
            from .features import RecorderPermission

            meetings = self.window.meetings
            if blocker := meetings.voice_blocker():
                raise UserError(blocker)
            mic = meetings.mic
            name = " ".join(c for c in mic.name.split() if c)
            plan = RecorderPermission(
                cmd,
                heard.origin,
                name,
                microphone=mic.selected,
                language=meetings.mode.currentData(),
                transcript=meetings.voice_language(),
            )
            self.request_approval(heard, plan, False)
            return
        if cmd.kind == "nova":
            meter.finish("feedback")
            if cmd.value in ("desktop", "bench"):
                self.window.tabs.setCurrentIndex(getattr(self.window, cmd.value + "_index"))
                self.window.showNormal()
                self.window.raise_()
                self.message(self.hint())
            else:
                self.stop(destination=cmd.value)
            return
        if cmd.kind == "suggest":
            meter.profile += "_local"
            meter.enter("local_ai")
            self.asking = heard
            self.message("Matching a local command… Say “cancel” to discard it.")
            notify = self.report

            def propose_local():
                try:
                    from .matching import resolve, router

                    proposal = resolve(meter, router(), cmd, cmd.value)
                    notify("proposal", (heard, proposal, ""))
                except Exception as exc:
                    notify(
                        "proposal",
                        (
                            heard,
                            None,
                            str(exc) if isinstance(exc, UserError) else "Could not load E5. Run Offline check.",
                        ),
                    )

            threading.Thread(target=propose_local, daemon=True).start()
            return
        if cmd.kind == "ask":
            if not self.assistant:
                raise UserError("Model requests are off. Enable “ask” on the Desktop page.")
            meter.profile += "_ask"
            self.asking = heard
            self.message("Waiting for a model suggestion. Say “cancel” to discard it.")
            self.assistant.request(heard)
            return
        meter.enter("check")
        if cmd.kind in (
            "grid",
            "hide",
            "back",
            "screen",
            "screens",
            "next_screen",
            "previous_screen",
            "zoom",
            "help",
            "dock",
            "windows",
        ):
            self.local(heard)
        else:
            self.prepare(heard, cmd)

    def local(self, heard):
        cmd = heard.command
        text = self.hint()
        painted = False
        if cmd.kind == "dock":
            self.bar.bottom = not self.bar.bottom
            text = "Voice bar moved."
        elif cmd.kind == "screens":
            self.grid = None
            self.history = []
            self.windows = []
            self.items = []
            for n, screen in enumerate(displays(), 1):
                area = self.win.screen_rect(screen)
                marker = Display()
                self.markers.append(marker)
                marker.draw(screen, area, items=[f"Screen {n}    /    \u2067מסך {n}\u2069"])
            text = (
                f"Choose a display by number. Try “{self.example('screen two')}” or “{self.example('hide')}”."
            )
        elif cmd.kind in ("help", "windows"):
            self.grid = None
            self.history = []
            available = self.win.list_windows() if cmd.kind == "windows" else []
            self.windows = available[:20]
            if cmd.kind == "windows" and not self.windows:
                raise UserError("No switchable windows found.")
            self.items = (
                self.help_examples()
                if cmd.kind == "help"
                else [f"{n}    {caption(name)}" for n, (_, name) in enumerate(self.windows, 1)]
            )
            text = (
                f"Use “{self.example('hide')}” or “{self.example('הסתר')}” to dismiss."
                if cmd.kind == "help"
                else ("Showing 20 of " + str(len(available)) + ". " if len(available) > 20 else "")
                + f"Choose a window by number, for example “{self.example('window two')}”."
            )
            painted = True
        else:
            self.items = []
            self.windows = []
            if cmd.kind in ("grid", "screen", "next_screen", "previous_screen", "hide"):
                if cmd.kind == "grid" and self.follow_window and hasattr(self.win, "monitor_point"):
                    point = self.win.monitor_point(self.win.front())
                    if point is not None:
                        self.display_point(point)
                self.follow_window = False
                if cmd.kind in ("screen", "next_screen", "previous_screen"):
                    screens = displays()
                    index = (
                        int(cmd.value) - 1
                        if cmd.kind == "screen"
                        else (screens.index(self.screen) + (1 if cmd.kind == "next_screen" else -1))
                        % len(screens)
                    )
                    if not 0 <= index < len(screens):
                        raise UserError(f"Windows reports {len(screens)} screen(s).")
                    self.screen = screens[index]
                    self.monitor_box.setCurrentIndex(index)
                self.area = self.win.screen_rect(self.screen)
                # Choosing a monitor moves the voice bar. Numbered cells
                # are opt-in and only follow a display switch if already on.
                show = cmd.kind == "grid" or cmd.show_grid or self.grid is not None
                self.grid = self.area if show and cmd.kind != "hide" else None
                self.history = []
            elif cmd.kind == "back":
                if self.grid is not None:
                    self.grid = self.history.pop() if self.history else self.area
            elif cmd.kind == "zoom":
                if self.grid is None:
                    raise UserError(f"Say the button name, for example “{self.example('click Save')}”.")
                current = self.grid
                parts = []
                for d in cmd.value:
                    parts.append(current)
                    current = current.part(d)
                if min(current.width, current.height) < 3:
                    raise UserError(
                        f"Zoom limit. Choose a numbered cell, for example “{self.example('click two')}”."
                    )
                self.history.extend(parts)
                self.grid = current
            painted = self.grid is not None
            text = (
                f"Display {displays().index(self.screen) + 1}   ·   Zoom, move or click by number. Use “{self.example('move bar')}” to reveal a target."
                if painted
                else "Overlay hidden."
                if cmd.kind in ("hide", "back")
                else f"Voice bar on display {displays().index(self.screen) + 1}. Buttons are found in the active window."
            )
        self.feedback(heard.meter, text, overlay=painted)
        if cmd.kind == "grid":
            self.replies.say(("grid",), text=heard.text, action=True)

    def display_point(self, point):
        if self.area.contains(point):
            return
        for i, screen in enumerate(displays()):
            area = self.win.screen_rect(screen)
            if area.contains(point):
                self.screen, self.area = screen, area
                self.monitor_box.setCurrentIndex(i)
                self.grid, self.history, self.items, self.windows = None, [], [], []
                return
        raise UserError(f"Point is outside the visible displays. Try “{self.example('show screens')}”.")

    def prepare(self, heard, cmd, *, from_model=False):
        if layout_stamp() != self.topology or self.win.screen_rect(self.screen) != self.area:
            raise UserError("The display layout changed. Restart listening to refresh your displays.")
        if cmd.kind in (*destinations.DESTINATIONS, *media.KINDS) and from_model:
            raise UserError("Request this action directly.")
        if cmd.kind == "current_page" and (from_model or cmd.value):
            raise UserError("Ask directly to open the current page in Chrome.")
        if cmd.kind == "link":
            from .launch import voice_url

            voice_url(cmd.value)
        if cmd.kind == "site":
            from .launch import saved_site

            url = saved_site()
            if not url or len(url) > 144 or "?" in url or "#" in url:
                raise UserError("Save a short address without a query or fragment on the Desktop page first.")
            cmd = replace(cmd, value=url)
        point = chosen = None
        if cmd.kind == "bind":
            chosen = self.win.identify(heard.origin[0])
            if not chosen or cmd.value not in BINDABLE:
                raise UserError("Select a standard app window before remembering it.")
        if cmd.kind == "app":
            name, images, _ = APPLICATIONS[cmd.value]
            if cmd.value in self.remembered:
                chosen = self.remembered[cmd.value]
                if self.win.identify(chosen.hwnd) != chosen:
                    self.remembered.pop(cmd.value, None)
                    raise UserError("The remembered window closed. Remember the new window first.")
            else:
                matches = [
                    (target, title)
                    for target, title in self.win.list_windows()
                    if self.win.executable(target) in images
                ]
                if not matches:
                    hint = (
                        f" For a terminal, use “{self.example('remember window as ' + name)}” there."
                        if cmd.value in BINDABLE
                        else ""
                    )
                    raise UserError(
                        f"{name} is not in the current window list. Try “{self.example('show windows')}”."
                        + hint
                    )
                if len(matches) > 1:
                    self.grid = None
                    self.history = []
                    self.windows = matches[:20]
                    self.items = [f"{n}    {caption(title)}" for n, (_, title) in enumerate(self.windows, 1)]
                    self.feedback(
                        heard.meter,
                        (f"Showing 20 of {len(matches)}. " if len(matches) > 20 else "")
                        + f"Choose a {name} window   ·   {self.example('window two')}   ·   {self.example('חלון שתיים')}",
                        overlay=True,
                    )
                    return
                chosen = matches[0][0]
        if cmd.kind == "window":
            n = int(cmd.value)
            if not 1 <= n <= len(self.windows):
                raise UserError(f"Use “{self.example('show windows')}” first and choose a listed number.")
            chosen, title = self.windows[n - 1]
            if self.win.title(chosen) != title:
                raise UserError(f"Window changed. Try “{self.example('show windows')}” again.")
        if cmd.kind in ("move", "click", "double", "right", "scroll"):
            if cmd.value and cmd.kind != "scroll" and self.grid is None:
                raise UserError(f"Say the button name, for example “{self.example('click Save')}”.")
            point = (
                self.grid.part(cmd.value).center() if cmd.value and cmd.kind != "scroll" else heard.origin[2]
            )
            if not self.area.contains(point):
                # “Click here” always means the pointer. Show the correct
                # display name and crosshair even if another grid was selected.
                if cmd.kind == "scroll":
                    if self.grid is not None:
                        raise UserError(
                            f"The pointer is on another display. Say “{self.example('hide')}” to dismiss the overlay first."
                        )
                    # A stale pointer may still cover the previous window. Only
                    # change the selected display once win.plan verifies ownership.
                else:
                    self.display_point(point)
        visual = cmd.kind in ("label", "locate")
        if visual:
            if not self.local_sight:
                raise UserError("Enable “Find buttons by name” on Desktop to click a visible label.")
            self.grid, self.history, self.items, self.windows = None, [], [], []
            self.overlay.hide()
            heard.meter.profile += "_label"
            heard.meter.enter("observe")
        page = cmd.kind == "current_page"
        if visual or page or check_field(cmd) or cmd.kind == "sound":
            self.checking = heard
            self.message(
                "Looking for the label in the active window…"
                if visual
                else "Checking the active web page…"
                if page
                else "Checking the default audio output…"
                if cmd.kind == "sound"
                else "Checking the focused text field…"
            )
            notify = self.report
            win = self.win

            def verify_field():
                try:
                    if visual:
                        from . import locator

                        safe = locator.plan(cmd, heard.origin)
                    else:
                        safe = win.plan(cmd, heard.origin)
                    notify("field", (heard, safe, ""))
                except Exception as exc:
                    notify(
                        "field",
                        (
                            heard,
                            None,
                            str(exc)
                            if isinstance(exc, UserError)
                            else (
                                "Which button? Say its full visible name, for example “click Save As”."
                                if visual
                                else "Click inside the browser page and try again."
                                if page
                                else "Check the default Windows audio output."
                                if cmd.kind == "sound"
                                else "No verified text field."
                            ),
                        ),
                    )

            threading.Thread(target=verify_field, daemon=True).start()
            return
        # Hit testing must see the target window, even when our own bar
        # currently covers it. A cross-display scroll still needs proof
        # of pointer ownership before we move any overlay to that screen.
        if point is not None and self.area.contains(point):
            self.bar.keep_clear(self.screen, self.area, point)
        plan = self.win.plan(cmd, heard.origin, point, chosen)
        if getattr(self, "display_guard", None):
            plan = self.display_guard.bind(plan)
        if point is not None and cmd.kind == "scroll" and not self.area.contains(point):
            self.display_point(point)
            self.bar.keep_clear(self.screen, self.area, point)
        immediate = (
            cmd.kind in ("move", "scroll")
            or (self.quick_tabs and cmd.kind == "key" and cmd.value in QUICK_TABS)
            or (
                self.quick
                and (cmd.kind in ("window", "app") or (cmd.kind == "key" and cmd.value == "switch windows"))
            )
        )
        if immediate and not from_model and not self.typed_only:
            self.execute(heard, plan)
            return
        self.request_approval(heard, plan, from_model)

    def request_approval(self, heard, plan, from_model):
        if getattr(self, "display_guard", None):
            plan = self.display_guard.bind(plan)
        fresh = [d for d in CHALLENGE if d != getattr(self, "last_digit", "")]
        choices = [d for d in fresh if d not in plan.command.value]
        digit = self.last_digit = secrets.choice(choices or fresh)
        self.pending = Pending(plan, digit, time.perf_counter() + EXPIRY, heard.meter, self.area, from_model)
        self.feedback(heard.meter, self.approval_text(self.pending), proposal=True)
        self.replies.say((phrase(plan.command, before=True), "code" + digit), text=heard.text)

    def approval_text(self, p):
        plan = p.plan
        action = ("Model suggestion   ·   " if p.from_model else "") + describe(plan.command)
        app = getattr(plan, "application", "")
        if app and plan.command.kind not in (
            *destinations.DESTINATIONS,
            "sound",
            "site",
            "link",
            "current_page",
            "chrome",
            "app",
            "bind",
            "window",
        ):
            name = next((title for title, names, _ in APPLICATIONS.values() if app in names), app)
            action += "   ·   " + name
        if getattr(plan, "evidence", None):
            action += "   ·   " + plan.evidence.source
        if plan.point:
            action += (
                f"   ·   Display {displays().index(self.screen) + 1}   ·   {plan.point[0]}, {plan.point[1]}"
            )
        en, he = self.words
        if self.typed_only:
            return f"{action}   ·   \u2068{caption(plan.display)}\u2069?\nCheck the target first. Expires in {p.remaining} seconds."
        english = f"{en}, confirm {p.digit}" if self.mode == "hands" else f"Hold F8   ·   Confirm {p.digit}"
        hebrew = f"{he}, אשר {p.digit}" if self.mode == "hands" else f"לחצו על F8 ואמרו אשר {p.digit}"
        retry = (
            "Once Nova is quiet, repeat the code below.   ·   כשהדיבור יסתיים, חזרו על האישור\n"
            if p.repeat
            else ""
        )
        if plan.command.kind == "record":
            return (
                retry + f"Room only via \u2068{plan.display}\u2069   ·   Transcript: {plan.transcript}\n"
                f"Saved on this PC. Nothing uploaded. Confirm only if everyone agrees.   ·   {english}   ·   {p.remaining} s\n"
                f"\u2067שמירה במחשב בלבד. האם כולם מסכימים להקלטה? לאישור, {hebrew}.\u2069"
            )
        return (
            retry + f"{action}   ·   \u2068{caption(plan.display)}\u2069?\n"
            f"{english}     ·     Expires in {p.remaining} s. No action on timeout.\n"
            f"\u2067{hebrew}     ·     ללא אישור תוך {p.remaining} שניות לא תתבצע פעולה.\u2069"
        )

    def execute(self, heard, plan):
        self.last_action = plan.command
        self.executing = heard
        self.windows = []
        self.items = []
        if plan.command.kind not in ("move", "scroll"):
            self.grid = None
            self.history = []
        self.overlay.hide()
        cancel = self.action_cancel = (
            DispatchStop(self.display_guard, plan.point_bounds)
            if getattr(self, "display_guard", None)
            else threading.Event()
        )
        notify = self.report
        meter = heard.meter
        meter.enter("dispatch")
        if plan.command.kind == "type":
            self.message("Typing… Say “cancel” to stop.")
        elif heard.command.kind == "confirm":
            # The code is consumed. Clear the prompt and hide its approval
            # button before the worker can send any input, including clicks.
            self.message("Applying the action… Say “cancel” to stop.")
            if plan.point:
                self.bar.keep_clear(self.screen, self.area, plan.point)

        def run():
            issue = ""

            def accepted():
                cmd = plan.command
                outcome = (
                    "switch"
                    if cmd.kind in ("window", "app")
                    else "pointer"
                    if cmd.kind in ("move", "locate")
                    else "launch"
                    if cmd.kind in (*destinations.DESTINATIONS, "site", "link", "current_page", "chrome")
                    else "minimized"
                    if cmd.kind == "key" and cmd.value == "minimize"
                    else "sent"
                )
                meter.finish(outcome)

            try:
                self.win.execute(plan, cancel, accepted)
                if meter.active:
                    raise UserError("Windows did not acknowledge this action.")
            except Exception as exc:
                issue = str(exc) if isinstance(exc, UserError) else "Could not send Windows input."
                meter.finish("stopped" if cancel.is_set() else "failed")
            finally:
                notify("ran", (heard, issue))

        threading.Thread(target=run, daemon=True).start()
