"""Meetings workspace. No desktop voice session can run during recording or note generation."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from PySide6.QtCore import QEvent, QObject, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import UserError, meeting_audio, meeting_notes, microphones, settings
from .glass import Combo
from .mic_ui import Level, MicrophonePanel
from .policy import parse
from .vocabulary import read_terms

RECORD = "Record meeting  ·  הקלטת פגישה"
STOP = "Stop and save  ·  עצירה ושמירה"
READY = "Ready to record"
REVIEW = "Check names and dates. Nova does not identify speakers."


class Badge(QWidget):
    """Controls stay visible when the main window is minimized."""

    def __init__(self, owner, label, button, voice_wake=None):
        super().__init__(
            None, Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.FramelessWindowHint
        )
        self.setWindowTitle("Nova meeting recorder")
        self.setObjectName("recorder")
        self.setStyleSheet("QWidget#recorder {background:#161f2c;border:1px solid #46586e;border-radius:8px;}")
        self.owner = owner
        self.clock = label("●  Starting…", "label")
        self.pause = button("Pause", owner.toggle)
        self.pause.setEnabled(False)
        self.stop = button("Stop", owner.finish, "stop")
        box = QVBoxLayout(self)
        line = QHBoxLayout()
        box.addLayout(line)
        line.addWidget(self.clock, 1)
        self.level = Level(small=True)
        self.level.setMaximumWidth(96)
        line.addWidget(self.level)
        line.addWidget(self.pause)
        line.addWidget(self.stop)
        self.hint = label("")
        box.addWidget(self.hint)
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint.setVisible(bool(voice_wake))
        self.voice_failed = False
        self.stop_hint = ""
        if voice_wake:
            from .voice_commands import WAKE_NAMES

            en, he = WAKE_NAMES[voice_wake]
            self.stop_hint = f"“{en}, stop recording”   ·   \u2067״{he}, עצור הקלטה״\u2069"
            self.hint.setText("Preparing voice controls…")
        self.setMinimumWidth(386)

    def closeEvent(self, event):
        self.owner.finish()
        event.ignore()


class MeetingResize(QObject):
    def __init__(self, owner):
        super().__init__(owner.window)
        self.owner = owner
        owner.window.installEventFilter(self)

    def eventFilter(self, source, event):
        if event.type() == QEvent.Type.Resize:
            self.owner.resize_controls(event.size().width() < 740)
        return False


class Meetings:
    def __init__(self, window, layout, label, button, row):
        self.window = window
        self.controls = self.badge = None
        self.label, self.button = label, button
        self.duration = 0
        self.stale = False
        self.dirty = set()
        self.updating = False
        self.saved = None
        self.partial = False
        self.dropouts = 0
        self.interrupted = False
        self.unverified = False
        self.previous = None
        self.retry_lines = None
        self.transcript_mode = None
        self.next_folder = None
        self.talking = False
        self.notes_lang = "he"
        self.handoff = False
        self.title = QLineEdit()
        self.title.setAccessibleName("Meeting title")
        self.title.setMaxLength(130)
        self.title.setPlaceholderText("Meeting title (optional)   ·   שם הפגישה")
        self.mode = Combo()
        self.mode.setAccessibleName("Languages spoken in the meeting")
        self.mode.setToolTip(
            "Spoken language for recording or import. To change an existing transcript, choose Retry transcript."
        )
        self.mode.addItem("Hebrew + English terms", "he")
        self.mode.addItem("English", "en")
        self.mode.addItem("Hebrew · Whisper", "whisper")
        self.language = Combo()
        self.language.setAccessibleName("Language for minutes")
        self.language.setToolTip("Language for minutes")
        self.language.addItem("עברית", "he")
        self.language.addItem("English", "en")
        self.record = button(RECORD, self.start, "primary")
        self.open = button("Import WAV…", self.import_wav, "", "Open a local mono WAV recording")
        self.folder = button("Show folder", self.show_folder, "quiet")
        self.choose = button("Change folder…", self.choose_folder, "quiet")
        self.retry = button("Retry transcript", self.retry_transcript)
        self.retry.setToolTip("Transcribe this WAV again on this PC using the selected spoken language.")
        self.draft = button("Save older draft…", self.save_draft)
        self.restore = button(
            "Restore draft", self.restore_draft, "quiet", "Switch between the current and previous draft"
        )
        self.pause = button("Pause", self.toggle)
        self.pause.hide()
        self.new = button("New meeting", self.reset, "quiet")
        self.clock = label("00:00:00", "section")
        self.clock.setAccessibleName("Recording time")
        self.state = label(READY, "label", True)
        self.location = label("", "small", True)
        self.location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.location.hide()
        layout.addLayout(row(self.record, self.open, self.pause, None, self.choose, self.clock))
        self.mic = MicrophonePanel(self, layout, label, button, row)
        self.room_note = label(
            "Desktop and voice tests use this mic too. It records the room only. Voices in your headphones may be missing. Nova doesn’t identify speakers.",
            "small",
            True,
        )
        layout.addWidget(self.room_note)
        layout.addLayout(row((self.state, 1), self.folder))
        layout.addWidget(self.location)
        layout.addLayout(row((self.title, 1), self.new, self.mode))
        self.views = QStackedWidget()
        self.tabs = []
        self.editors = []
        for index, name in enumerate(("Transcript", "Summary")):
            editor = QPlainTextEdit()
            editor.setAccessibleName(name)
            editor.setMinimumHeight(96)
            editor.setTabChangesFocus(True)
            self.views.addWidget(editor)
            self.editors.append(editor)
            b = button(name, lambda checked=False, i=index: self.view(i), "voiceMode")
            b.setCheckable(True)
            self.tabs.append(b)
        self.transcript, self.notes = self.editors
        self.transcript.setPlaceholderText(
            "Record, import a WAV file or paste a transcript. Then review the text and choose Summarize.\n\n"
            "הקליטו פגישה, ייבאו הקלטה או הדביקו תמלול. לאחר הבדיקה, בחרו בסיכום."
        )
        self.notes.setPlaceholderText(
            "Your executive summary, decisions, action items and open questions appear here."
        )
        self.title.textChanged.connect(self.title_changed)
        self.transcript.textChanged.connect(self.edited)
        self.notes.textChanged.connect(self.notes_changed)
        self.export = button("Export…", self.export_file)
        self.generate = button("Review and summarize  ·  סיכום", self.ask, "primary")
        layout.addLayout(row(*self.tabs, None))
        layout.addWidget(self.views, 1)
        self.notice = label("", "small", True)
        self.notice.hide()
        layout.addWidget(self.notice)
        self.warning = label("", "error", True)
        self.recipient = label("", "small", True)
        self.connect = button(
            "Set up server", lambda: self.window.tabs.setCurrentIndex(self.window.connection_index), "quiet"
        )
        layout.pin(row((self.warning, 1), self.retry, self.draft, self.restore))
        layout.pin(row((self.recipient, 1), self.connect))
        self.out_lang = label("Summary in")
        layout.pin(row(self.export, None, self.out_lang, self.language, self.generate))
        self.compact = False
        self.resize_filter = MeetingResize(self)
        self.view(0)

    def title_changed(self):
        if self.updating:
            return
        for i, editor in enumerate(self.editors):
            if editor.toPlainText():
                self.dirty.add(i)
        self.sync()

    def resize_controls(self, compact):
        if compact != self.compact:
            self.compact = compact
            self.generate.setText("Summarize · סיכום" if compact else "Review and summarize  ·  סיכום")
            self.retry.setText("Retry" if compact else "Retry transcript")
            self.restore.setText("Restore" if compact else "Restore draft")
            self.draft.setText("Save draft…" if compact else "Save older draft…")
            self.update_export_label()
            self.sync()

    def update_export_label(self):
        minutes = self.views.currentIndex() == 1
        self.export.setText("Save…" if self.compact else ("Save summary…" if minutes else "Save transcript…"))
        self.export.setAccessibleName("Save summary" if minutes else "Save transcript")

    def message(self, text, *, error=False):
        self.notice.setText(text)
        self.notice.setVisible(bool(text))
        if error:
            from .ui import reveal

            reveal(self.notice)

    def view(self, index):
        self.views.setCurrentIndex(index)
        for i, b in enumerate(self.tabs):
            b.setChecked(i == index)
        self.update_export_label()
        if hasattr(self.window, "bench"):
            self.sync()

    @property
    def unsaved(self):
        return bool(self.dirty)

    def edited(self):
        if self.updating:
            return
        self.dirty.add(0)
        if self.previous:
            self.previous = (*self.previous[:2], True)
        if self.notes.toPlainText():
            self.stale = True
            self.message("")
        self.sync()

    def notes_changed(self):
        if not self.updating:
            self.dirty.add(1)
            self.sync()

    def sync(self):
        w = self.window
        idle = w.job is None
        recording = w.job == "meeting_record"
        cfg = w.cfg
        testing = w.job == "mic_test"
        active = recording or testing
        has_text = bool(self.transcript.toPlainText().strip())
        has_notes = bool(self.notes.toPlainText()) or self.views.currentIndex() == 1
        content = bool(has_text or self.saved or has_notes)
        self.mic.sync(idle, recording, testing)
        self.choose.setText("Folder…" if self.compact else "Change folder…")
        self.record.setVisible(not testing)
        self.record.setEnabled(
            (idle and self.mic.available)
            or (recording and self.controls is not None and not self.controls.stopped.is_set())
        )
        self.record.setText(
            ("Stop and save" if self.compact else STOP)
            if recording
            else ("Record meeting" if self.compact else RECORD)
        )
        self.record.setToolTip("Stop and save the recording" if recording else "Record with " + self.mic.name)
        style = "stop" if recording else "primary"
        if self.record.objectName() != style:
            self.record.setObjectName(style)
            self.record.style().unpolish(self.record)
            self.record.style().polish(self.record)
        self.open.setVisible(not active)
        self.new.setVisible(content and idle)
        self.clock.setVisible(recording or self.duration > 0)
        self.room_note.setVisible(not content and not active)
        self.title.setVisible(not active)
        self.mode.setVisible(not active)
        self.state.setVisible(active or self.state.text() != READY)
        self.location.setVisible(bool(self.saved and not recording))
        self.folder.setVisible(bool(self.saved and idle))
        for tab in self.tabs:
            tab.setVisible(has_notes)
        for control in (self.export, self.language, self.generate):
            control.setVisible(not active and (has_text or has_notes))
        self.out_lang.setVisible(not active and not self.compact and (has_text or has_notes))
        self.pause.setVisible(recording)
        self.pause.setEnabled(recording and self.talking)
        for item in (self.open, self.new, self.connect, self.mode, self.language, self.title):
            item.setEnabled(idle)
        self.choose.setVisible(idle and not content)
        self.folder.setEnabled(idle)
        minutes = self.views.currentIndex() == 1
        self.retry.setVisible(idle and self.saved is not None and not self.interrupted and not minutes)
        self.draft.setVisible(idle and self.stale and minutes)
        self.restore.setVisible(idle and self.previous is not None and minutes)
        warnings = []
        if self.partial:
            warnings.append(
                "Recording interrupted · הקלטה חלקית" if self.interrupted else "Partial transcript · תמלול חלקי"
            )
        if self.unverified:
            warnings.append("Imported audio · completeness unknown.")
        if self.dropouts:
            warnings.append(f"Audio cut out {self.dropouts} time(s). Check what was missed.")
        if self.stale:
            warnings.append("Summary needs an update.")
        self.warning.setText("   ".join(warnings))
        self.warning.setVisible(bool(warnings))
        self.transcript.setReadOnly(not idle)
        self.notes.setReadOnly(not idle or self.stale)
        self.export.setEnabled(
            idle
            and bool(self.views.currentWidget().toPlainText().strip())
            and not (self.stale and self.views.currentIndex() == 1)
        )
        self.generate.setEnabled(idle and bool(cfg.url) and bool(self.transcript.toPlainText().strip()))
        self.connect.setVisible(not cfg.url and has_text and idle)
        self.recipient.setVisible(not active)
        self.recipient.setToolTip("")
        if cfg.url:
            try:
                target = parse(cfg)
                host = self.recipient.fontMetrics().elidedText(
                    target.authority, Qt.TextElideMode.ElideMiddle, 220
                )
                self.recipient.setText(f"Only text you approve goes to {host}. Audio stays on this PC.")
                self.recipient.setToolTip(target.authority)
            except UserError:
                self.generate.setEnabled(False)
                self.connect.show()
                self.recipient.setText("Check the server address before creating minutes.")
        else:
            self.recipient.setText(
                "Audio stays on this PC. Set up your server in Connection for summaries."
                if not has_text
                else "Set up your server to summarize. Only approved text will be sent."
            )
        self.tabs[1].setEnabled(bool(self.notes.toPlainText()) or self.views.currentIndex() == 1)

    def confirm_clear(self):
        if not self.unsaved and not self.previous:
            return True
        return self.window.approve_request(
            "Leave these notes?",
            "Keep your work",
            "Unsaved text and previous drafts will be lost. Saved recordings stay on this PC. Choose Cancel to save your work first.",
            "Discard changes",
        )

    def clear(self):
        self.updating = True
        for e in self.editors:
            e.clear()
            e.document().clearUndoRedoStacks()
        self.updating = False
        self.duration = 0
        self.mic.reset()
        self.stale = False
        self.dirty.clear()
        self.pause.setText("Pause")
        self.saved = None
        self.transcript_mode = None
        self.partial = False
        self.dropouts = 0
        self.interrupted = False
        self.unverified = False
        self.previous = None
        self.retry_lines = None
        self.clock.setText("00:00:00")
        self.state.setText(READY)
        self.location.clear()
        self.location.hide()
        self.message("")
        self.view(0)

    def reset(self):
        if self.window.job is None and self.confirm_clear():
            self.clear()
            self.title.clear()
            self.title.setFocus()

    def choose_folder(self):
        value = QFileDialog.getExistingDirectory(
            self.window,
            "Folder for the next recording",
            "",
            QFileDialog.Option.DontUseNativeDialog | QFileDialog.Option.ShowDirsOnly,
        )
        if value:
            try:
                self.next_folder = settings.local_drive(settings.local_drive(Path(value)).resolve(strict=True))
                self.message(f"Next recording only · {self.next_folder}")
            except (OSError, UserError):
                self.message("Choose a local folder outside any sync service.", error=True)

    def show_folder(self):
        folder = self.saved.parent if self.saved else self.filename("folder")
        if folder:
            try:
                local = settings.local_drive(settings.local_drive(folder).resolve(strict=True))
                if local.is_dir() and QDesktopServices.openUrl(QUrl.fromLocalFile(str(local))):
                    return
            except (OSError, UserError):
                pass
            self.message("Could not open the local folder.")

    def filename(self, mode):
        try:
            folder = settings.file_name().parent / "Meetings"
            if mode in ("record", "folder") and self.next_folder:
                folder = self.next_folder
            folder.mkdir(parents=True, exist_ok=True)
            folder = settings.local_drive(folder.resolve())
        except (OSError, UserError):
            self.message("No writable local meetings folder. Check your Windows profile.", error=True)
            return None
        opts = QFileDialog.Option.DontUseNativeDialog
        when = datetime.now().strftime("%Y-%m-%d %H-%M-%S")
        if mode == "folder":
            return folder
        if mode == "record":
            return folder / f"Meeting {when} {uuid4().hex[:8]}.wav"
        if mode == "import":
            value, _ = QFileDialog.getOpenFileName(
                self.window, "Open a local meeting recording", str(folder), "Mono PCM (*.wav)", options=opts
            )
        else:
            name = f"Meeting {when} {mode}.docx"
            value, selected = QFileDialog.getSaveFileName(
                self.window,
                "Save a new local file",
                str(folder / name),
                "Word document (*.docx);;Plain text (*.txt)",
                options=opts | QFileDialog.Option.DontConfirmOverwrite,
            )
            if value and not Path(value).suffix:
                value += ".txt" if ".txt" in selected else ".docx"
        return Path(value) if value else None

    def start(self):
        if self.window.job == "meeting_record":
            return self.finish()
        if self.window.job is not None:
            return
        self.start_recording()

    def voice_blocker(self):
        """Check without leaving Desktop. Repeat at handoff in case the state changed."""
        if self.unsaved or self.previous:
            return "Open Meetings, save any drafts you need and choose New meeting first."
        if self.next_folder is not None:
            return "Choose Record meeting in Meetings to confirm your custom recording folder."
        if not self.mic.available:
            return "Choose an available microphone in Meetings before recording."
        return ""

    def voice_language(self):
        return self.mode.currentText()

    def start_from_voice(self, word="nova", *, microphone=None) -> bool:
        """Called only after explicit spoken consent and desktop microphone shutdown."""
        w = self.window
        from .voice_commands import WAKE_NAMES

        if w.job is not None or w.desktop.active or w.pending_close or word not in WAKE_NAMES:
            return False
        if microphone is None or not self.mic.available or microphone != self.mic.selected:
            w.footer.setText("Microphone changed. Review the microphone and ask again.")
            return False
        self.handoff = True
        try:
            w.tabs.setCurrentIndex(w.meeting_index)
        finally:
            self.handoff = False
        if blocker := self.voice_blocker():
            w.footer.setText("Recording did not start.")
            self.message(blocker, error=True)
            return False
        return self.start_recording(voice_wake=word, approved=microphone)

    def start_recording(self, *, voice_wake=None, approved=None):
        w = self.window
        if w.job is not None or w.desktop.active or w.pending_close:
            return False
        if (
            not self.mic.available
            or self.mic.selected is None
            or (voice_wake is not None and approved != self.mic.selected)
        ):
            self.message("Choose an available microphone before recording.", error=True)
            return False
        microphone = self.mic.selected
        mode = self.mode.currentData()
        revisions = self.revisions()
        path = self.filename("record")
        if not path:
            return False
        try:
            path = meeting_audio.local_file(path, (".wav",))
            terms = read_terms()
        except UserError as exc:
            self.message(str(exc), error=True)
            return False
        if voice_wake is None:
            if not self.confirm_clear():
                return False
            if not self.window.approve_request(
                "Record this meeting?",
                "Make sure everyone agrees",
                f"Microphone   {self.mic.name}\n"
                f"Transcript   {self.voice_language()}\n"
                "Records the room. Voices in headphones may be missing. Nova does not identify speakers.\n"
                "כל המשתתפים הסכימו להקלטה?\n\n"
                "Desktop voice is off. Use the floating bar to pause or stop.\n\n"
                "Nova saves audio locally (115 MB/hour). Choose a folder outside sync services. "
                "No text is sent without your approval.\n\n" + str(path),
                "Everyone agrees · Record",
            ):
                return False
        if w.job is not None or w.desktop.active or w.pending_close or self.revisions() != revisions:
            self.message("The meeting changed. Review it again before recording.", error=True)
            return False
        if not self.mic.available or microphone != self.mic.selected:
            self.message("The microphone changed. Check it and try again.", error=True)
            return False
        if mode != self.mode.currentData():
            self.message("The spoken language changed. Review it and try again.", error=True)
            return False
        self.next_folder = None
        self.begin(path, terms, True, voice_wake=voice_wake, microphone=microphone)
        return self.window.job == "meeting_record"

    def import_wav(self):
        if self.window.job is not None:
            return
        path = self.filename("import")
        if not path:
            return
        try:
            path = meeting_audio.local_file(path, (".wav",), new=False)
            terms = read_terms()
        except UserError as exc:
            self.message(str(exc), error=True)
            return
        if self.confirm_clear():
            self.begin(path, terms, False)

    def retry_transcript(self):
        if self.window.job or not self.saved or self.interrupted:
            return
        mode = self.mode.currentData()
        saved = self.saved
        try:
            path = meeting_audio.local_file(self.saved, (".wav",), new=False)
            terms = read_terms()
        except UserError as exc:
            self.message(str(exc), error=True)
            return
        if not self.window.approve_request(
            "Retry transcript",
            "Transcribe this WAV again?",
            f"Spoken language   {self.voice_language()}\n\n"
            "Nova works on this PC. You can review the new text before replacing your transcript. "
            "To switch languages, cancel and choose another language next to the meeting title.",
            "Retry locally",
        ):
            return
        if mode != self.mode.currentData() or self.saved != saved or self.interrupted:
            self.message("The language or recording changed. Review it and try again.", error=True)
            return
        self.begin(path, terms, False, retry=True)

    def begin(self, path, terms, recording, *, retry=False, voice_wake=None, microphone=None):
        w = self.window
        if w.job is not None:
            return
        if retry:
            self.retry_lines = []
            self.retry_revision = self.transcript.document().revision()
            self.retry_mode = self.mode.currentData()
        else:
            if self.saved or self.transcript.toPlainText() or self.notes.toPlainText():
                self.title.clear()
            self.clear()
            self.transcript_mode = self.mode.currentData()
        self.saved = path
        self.location.setText(
            self.location.fontMetrics().elidedText(path.name, Qt.TextElideMode.ElideMiddle, 460)
        )
        self.location.setToolTip(str(path))
        self.location.show()
        self.state.setText("Starting microphone…" if recording else "Reading WAV locally…")
        self.message(
            "Local transcript in progress. After it finishes, check names and who said what. No speaker identity is inferred."
        )
        mode = self.mode.currentData()
        controls = self.controls = meeting_audio.Controls()

        def publish(event, value):
            w.events.put(("meeting", (controls, event, value)))

        if recording:
            controls.microphone = microphone
            self.mic.reset("Starting…")
            if voice_wake:
                from .voice_commands import WAKE_NAMES

                controls.wake = voice_wake
                en, he = WAKE_NAMES[voice_wake]
                self.message(
                    f"“{en}, pause recording” or “{en}, stop recording”. Resume on the bar.\n"
                    f"\u2067״{he}, השהה הקלטה״ או ״{he}, עצור הקלטה״. להמשך לחצו על Resume בסרגל.\u2069"
                )
            self.badge = Badge(self, self.label, self.button, voice_wake)
            self.badge.adjustSize()
            from .overlay import position

            self.badge.bottom = False
            position(w.screen(), self.badge)
            self.badge.show()
            w.begin(
                "meeting_record",
                "Preparing recorder…",
                lambda status, stop: meeting_audio.capture(path, controls, stop, publish, mode, terms),
            )
        else:
            w.begin(
                "meeting_import",
                "Transcribing locally…",
                lambda status, stop: meeting_audio.from_wav(path, stop, publish, mode, terms),
            )

    def toggle(self):
        if not self.talking or not self.controls or self.controls.stopped.is_set():
            return
        paused = self.controls.change()
        self.mic.reset("Pausing…" if paused else "Resuming…")
        self.pause.setText("Resume" if paused else "Pause")
        self.badge.pause.setText(self.pause.text())
        self.state.setText("Pausing…" if paused else "Resuming…")
        self.badge.clock.setText("Pausing…" if paused else "Resuming…")
        self.badge.hint.setText("Pausing…" if paused else "Resuming…")

    def finish(self):
        if self.controls:
            self.controls.stop()
            self.mic.reset("Closing…")
            self.record.setEnabled(False)
            self.pause.setEnabled(False)
            self.state.setText("Stopping microphone…")
            if self.badge:
                self.badge.hint.hide()
                self.badge.clock.setText("Stopping…")
                self.badge.pause.setEnabled(False)
                self.badge.stop.setEnabled(False)

    def dismiss(self):
        self.talking = False
        self.mic.reset()
        if self.badge:
            self.badge.hide()
            self.badge.deleteLater()
            self.badge = None

    def event(self, event, value):
        if event == "level":
            if self.window.job == "mic_test":
                self.mic.sample(value)
            return
        if event == "dropout":
            self.dropouts = value
            self.sync()
            if self.badge:
                self.badge.clock.setStyleSheet("color:#ffbf66;font-weight:600;")
            QApplication.alert(self.window, 5000)
            return
        if event == "spoken_noise":
            epoch, noisy = value
            if (
                self.badge
                and not self.badge.voice_failed
                and not self.controls.stopped.is_set()
                and self.controls.snapshot() == (epoch, False)
            ):
                self.badge.hint.setText(
                    "Continuous sound. Use Pause or Stop." if noisy else self.badge.stop_hint
                )
            return
        if event == "spoken_unavailable":
            if self.badge:
                self.badge.voice_failed = True
                self.badge.stop_hint = "Voice off. Use Pause or Stop."
                if not self.controls.snapshot()[1]:
                    self.badge.hint.setText(self.badge.stop_hint)
            self.message("Voice controls are unavailable. Use Pause or Stop on the recording bar.", error=True)
            return
        if event in ("spoken_stop", "spoken_pause"):
            if not self.badge or self.badge.voice_failed or not self.controls or self.controls.stopped.is_set():
                return
            epoch, paused = self.controls.snapshot()
            if value is not None:
                heard_epoch, heard_at = value
                if paused or heard_epoch != epoch or not 0 <= perf_counter() - heard_at <= 2:
                    return
            if event == "spoken_stop":
                self.finish()
            elif not paused:
                self.toggle()
            return
        if event == "line" and self.retry_lines is not None:
            self.retry_lines.append(value)
        elif event == "line":
            self.updating = True
            self.transcript.appendPlainText(value)
            self.dirty.add(0)
            self.updating = False
        elif event == "tick":
            if self.retry_lines is not None:
                return
            self.duration, db = value
            self.clock.setText(meeting_audio.timestamp(self.duration))
            if self.badge and not self.controls.stopped.is_set() and not self.controls.snapshot()[1]:
                clipped = getattr(db, "clipped", False)
                self.badge.clock.setText(
                    ("●  Audio gap   " if self.dropouts else "●  REC    ") + self.clock.text()
                )
                self.state.setText(
                    "●  Recording   ·   "
                    + ("Too loud" if clipped else "Sound detected" if db > -48 else "Listening")
                )
                self.mic.sample(db)
        elif (
            event == "active"
            and self.badge
            and not self.controls.stopped.is_set()
            and not self.controls.snapshot()[1]
        ):
            self.talking = True
            self.pause.setEnabled(True)
            self.badge.pause.setEnabled(True)
            self.badge.clock.setStyleSheet("color:#ffa7ab;font-weight:600;")
            self.badge.clock.setText("●  REC    " + self.clock.text())
            self.badge.hint.setText(self.badge.stop_hint)
            self.state.setText("●  Recording")
            self.window.footer.setText("Meeting recording   ·   Desktop voice off")
        elif (
            event == "paused"
            and self.badge
            and not self.controls.stopped.is_set()
            and self.controls.snapshot()[1]
        ):
            self.mic.reset()
            self.state.setText("Paused   ·   Microphone off")
            self.badge.clock.setText("Ⅱ  Paused    " + self.clock.text())
            self.badge.hint.setText("Mic off. Click Resume.   ·   \u2067להמשך לחצו על Resume.\u2069")
            self.window.footer.setText("Paused   ·   No audio recorded")
        elif event == "draining":
            self.mic.show_stopped("Microphone off   ·   Finishing transcript…")
            self.dismiss()
            if value:
                self.interrupted = self.partial = bool(self.duration or self.transcript.toPlainText())
                self.message(value, error=True)
                self.window.footer.setText("Recording interrupted   ·   Finishing local transcript…")
                self.alert_recording_failure()
            else:
                self.window.footer.setText("Finishing local transcript…")
            self.window.cancel_button.setText("Stop transcription")
            self.window.cancel_button.setEnabled(True)
            self.sync()

    def alert_recording_failure(self):
        if not self.window.pending_close:
            if self.window.isMinimized():
                self.window.showNormal()
            self.window.raise_()
            QApplication.alert(self.window, 8000)

    def revisions(self):
        return self.transcript.document().revision(), self.notes.document().revision()

    def ask(self):
        w = self.window
        if w.job or w.pending_close or not w.cfg.url:
            return
        cfg, key = w.cfg, w.key
        revisions = self.revisions()
        # Show exactly the normalized text that the gateway will receive.
        text = meeting_notes.clean(self.transcript.toPlainText())
        lang = self.language.currentData()
        if not text:
            return
        if meeting_audio.REVIEW_ENGLISH in text:
            self.message(meeting_audio.REVIEW_INSTRUCTION, error=True)
            return
        try:
            endpoint = parse(cfg)
        except UserError as exc:
            self.message(str(exc), error=True)
            return
        detail = f"{cfg.model}\n{endpoint.url}\n\nSend this reviewed transcript ({len(text):,} characters) to this server to create an executive summary, minutes, decisions, actions and risks. Long meetings use multiple requests for sections and intermediate notes, with one retry per busy request. No audio or screenshots are sent."
        partial = self.partial
        unverified = self.unverified
        if unverified:
            detail = "Imported audio. Nova cannot verify whether anything is missing.\n\n" + detail
        if partial:
            detail = "Partial transcript. Missing speech may change the decisions or actions.\n\n" + detail
        if endpoint.url.startswith("http://"):
            detail += "\n\nThis connection uses unencrypted HTTP."
        if self.notes.toPlainText():
            detail += "\n\nNew notes will replace the current notes if generation succeeds."
        detail += "\n\nTranscript to send   ·   התמלול שיישלח\n\n" + text
        if not w.approve_request(
            "Review destination",
            "Create meeting notes?",
            detail,
            "Send partial text" if self.partial else "Send reviewed text · שליחה",
        ):
            return
        if (
            w.job
            or w.pending_close
            or cfg != w.cfg
            or key != w.key
            or self.revisions() != revisions
            or meeting_notes.clean(self.transcript.toPlainText()) != text
            or partial != self.partial
            or unverified != self.unverified
            or lang != self.language.currentData()
        ):
            self.message("Transcript or server changed. Review again.")
            return
        self.message("Preparing notes on your saved server. The transcript remains available if you stop.")
        self.output_language = lang
        self.approved_revisions = revisions
        w.begin(
            "meeting_notes",
            "Waiting for the meeting summary…",
            lambda status, stop: meeting_notes.generate(
                cfg, key, text, lang, stop, status, partial=partial, unverified=unverified
            ),
        )

    def apply_retry(self, lines, result):
        """Commit text and recognition settings together, only after review."""
        candidate = "\n".join(lines)
        if not candidate.strip() or result.segments <= result.gaps:
            return "No clear speech found. Your transcript is unchanged."
        original = self.transcript.toPlainText()
        if original and original != candidate:
            if not self.window.approve_request(
                "Review new transcript",
                "Replace your current transcript?",
                f"Spoken language   {self.voice_language()}\n\n"
                "Replacing removes your edits. Any summary will need an update. "
                "Choose Cancel to keep the current transcript.\n\n"
                "New transcript   ·   תמלול חדש\n\n" + candidate,
                "Replace transcript",
            ):
                return "Kept your current transcript."
        if (
            self.window.job
            or self.window.pending_close
            or self.transcript.document().revision() != self.retry_revision
            or self.mode.currentData() != self.retry_mode
            or self.saved != result.path
        ):
            return "The meeting changed. Kept your current transcript."
        self.transcript_mode = self.retry_mode
        if original != candidate:
            self.transcript.setPlainText(candidate)
        self.view(0)
        return ""

    def complete(self, name, value, *, error=False, stopped=False):
        self.dismiss()
        self.controls = None
        if (
            name == "meeting_notes"
            and not error
            and not stopped
            and self.revisions() != self.approved_revisions
        ):
            error = True
            value = "The transcript or notes changed. Review again before creating fresh notes."
        retry, self.retry_lines = self.retry_lines, None
        if retry is not None:
            if stopped or self.window.pending_close:
                reason = "Retry stopped. Kept your current transcript."
            elif error:
                reason = f"{value} Kept your current transcript."
            else:
                reason = self.apply_retry(retry, value)
            if reason:
                self.mic.show_stopped()
                self.message(reason, error=error)
                self.window.footer.setText("Transcript unchanged")
                self.sync()
                return
        if name in ("meeting_record", "meeting_import"):
            if name == "meeting_record" and error:
                # Cancelling the ASR backlog must never hide a capture or disk failure.
                stopped = False
                self.interrupted = bool(self.duration or self.transcript.toPlainText())
                if not self.interrupted:
                    self.saved = None
                    self.location.hide()
            if not error and not stopped:
                self.dropouts = max(self.dropouts, getattr(value, "dropouts", 0))
                self.interrupted = self.interrupted or value.interrupted
                self.unverified = value.unverified
            elif name == "meeting_import":
                self.unverified = True
            self.partial = self.saved is not None and bool(
                self.interrupted or self.dropouts or error or stopped or not value.segments or value.gaps
            )
        if error or stopped:
            self.mic.show_stopped()
            if name == "meeting_record" and value == microphones.CLOSING and not microphones.still_closing():
                value = "The driver closed. Check any partial recording before retrying."
            if error and name == "meeting_record" and self.notice.text() != value:
                self.alert_recording_failure()
            self.message(
                "Stopped. Any captured audio stays on this PC." if stopped else str(value), error=error
            )
            self.window.footer.setText("Stopped" if stopped else "Meeting action incomplete")
        elif name == "meeting_notes":
            if self.notes.toPlainText():
                self.previous = (self.notes.toPlainText(), self.notes_lang, self.stale)
            self.updating = True
            self.notes.setPlainText(value)
            self.updating = False
            self.stale = False
            self.dirty.add(1)
            self.notes_lang = self.output_language
            self.view(1)
            self.message(
                "Draft   ·   Verify names, decisions and dates. " + meeting_notes.SPEAKERS[self.notes_lang]
            )
            self.window.footer.setText("Executive summary and minutes ready")
        else:
            self.mic.show_stopped()
            self.duration = value.seconds
            self.clock.setText(meeting_audio.timestamp(value.seconds))
            self.message(
                f"{value.gaps} unclear sections. {REVIEW}"
                if value.segments
                else "No speech detected. Check your microphone level and WAV file."
            )
            self.window.footer.setText(
                "Recording saved locally" if name == "meeting_record" else "Local transcription finished"
            )
        self.sync()

    def restore_draft(self):
        if self.window.job or not self.previous:
            return
        old, language, stale = self.previous
        self.previous = (self.notes.toPlainText(), self.notes_lang, self.stale)
        self.notes_lang, self.stale = language, stale
        self.notes.setPlainText(old)
        self.message("Previous draft restored. Restore again to switch back.")

    def save_draft(self):
        if self.window.job or not self.stale:
            return
        path = self.filename("older draft")
        if path:
            try:
                marker = (
                    "טיוטה לפני תיקוני התמלול" if self.notes_lang == "he" else "Draft before transcript edits"
                )
                saved = meeting_notes.save(
                    path, self.export_title(), marker + "\n" + self.notes.toPlainText(), "", self.notes_lang
                )
            except UserError as exc:
                self.message(str(exc), error=True)
                return
            self.dirty.discard(1)
            self.message(f"Older draft saved locally · {saved}")

    def export_title(self):
        title = self.title.text()
        if self.unverified:
            title = ("Imported audio · completeness unknown  " + title).strip()
        return ("Partial transcript · תמלול חלקי  " + title).strip() if self.partial else title

    def export_file(self):
        if self.window.job:
            return
        minutes = self.views.currentIndex() == 1
        if minutes and self.stale:
            return
        revisions = self.revisions()
        path = self.filename("minutes" if minutes else "transcript")
        if not path:
            return
        if (
            self.window.job
            or self.window.pending_close
            or self.revisions() != revisions
            or minutes != (self.views.currentIndex() == 1)
            or (minutes and self.stale)
        ):
            self.message("The meeting changed. Review it again before exporting.")
            return
        try:
            title = self.export_title()
            transcript_language = "en" if (self.transcript_mode or self.mode.currentData()) == "en" else "he"
            saved = meeting_notes.save(
                path,
                title,
                self.notes.toPlainText() if minutes else "",
                "" if minutes else self.transcript.toPlainText(),
                self.notes_lang if minutes else transcript_language,
            )
        except UserError as exc:
            self.message(str(exc), error=True)
            return
        self.views.currentWidget().document().setModified(False)
        self.dirty.discard(self.views.currentIndex())
        self.message("Saved locally   ·   " + str(saved))
