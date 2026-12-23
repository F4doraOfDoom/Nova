"""High-contrast graphite workspace, quiet left rail and a single primary action."""

STYLE = """
QWidget {color:#e9edf3; font-size:14px;}
QMainWindow, QWidget#canvas, QScrollArea#outer, QWidget#viewport, QStackedWidget {background:transparent; border:0px;}
QLabel {background:transparent;}
QLabel#brand {font-family:"@serif"; font-weight:620; font-size:29px; padding-top:4px; color:#fcfdff; letter-spacing:-0.75px;}
QLabel#edition {color:#cad6e3; font-size:12px; font-weight:550; padding-left:11px;}
QLabel#version {font-family:"@mono"; color:#a1afc2; font-size:11px; padding-left:11px;}
QLabel#navHeading {color:#95a4b7; font-weight:600; font-size:10px; letter-spacing:1.25px; padding:7px 11px;}
QLabel#small {color:#bac6d4; font-size:13px;}
QLabel#label {color:#e6ebf2; font-weight:550; font-size:13px;}
QLabel#headline {font-family:"@serif"; padding-top:4px; color:#f8fafc; font-size:25px; font-weight:580; letter-spacing:-0.45px;}
QLabel#section {font-size:15px; font-weight:620; color:#f1f5fa;}
QLabel#note {background:rgba(43,72,103,118); border-left:3px solid #659ff9; border-radius:4px; padding:10px 13px; color:#d9e8fa; font-size:13px;}
QLabel#error {background:#3c2327; border-left:3px solid #ff8990; border-radius:4px; padding:10px 13px; color:#ffdadb; font-size:13px;}
QWidget#footer {border-top:1px solid rgba(167,187,218,41); background:rgba(13,18,24,89);}
QLabel#status {color:#becad8; font-size:12px;}
QLineEdit, QPlainTextEdit, QComboBox {
 background:rgba(9,14,20,172); color:#f8fafc; border:1px solid #45505f; border-radius:6px;
 padding:8px 10px; selection-background-color:#245ebe; selection-color:white; placeholder-text-color:#97a4b6;
}
QLineEdit#code {font-family:"@mono"; font-size:13px;}
QLineEdit:focus,QPlainTextEdit:focus,QComboBox:focus {border:1px solid #76afff; background:#101822;}
QLineEdit:disabled,QPlainTextEdit:disabled,QComboBox:disabled {color:#9cabbf; background:rgba(21,26,34,150); border-color:#35404c;}
QPlainTextEdit#log {font-size:13px; background:rgba(12,16,22,137); border-color:#36404c; color:#d7e0ea;}
QFileDialog, QFileDialog QAbstractItemView, QFileDialog QHeaderView::section {background:#171f29; color:#e9edf3; alternate-background-color:#202b38; selection-background-color:#2254a3; selection-color:#ffffff;}
QFileDialog QHeaderView::section {border: 1px solid #414d5c; padding:5px;}
QFileDialog QToolButton { background: #263342; color:#e9edf3; }
QComboBox QAbstractItemView {background:#202731; border:1px solid #596574; color:#e5ebf4; selection-background-color:#265aaa; outline:none; padding:3px;}
QComboBox QLineEdit {border:none; padding:0px; background:transparent;}
QComboBox::drop-down {subcontrol-origin:padding; subcontrol-position:top right; background:transparent; width:25px; border:none;}
QComboBox::down-arrow {image:none; width:0px; height:0px;}
QPushButton {border:1px solid #475364; background:#29323d; color:#e9eef6; padding:8px 15px; border-radius:6px; font-weight:550; font-size:13px; min-height:18px;}
QPushButton:hover {border-color:#8292a8; background:#354150;}
QPushButton:pressed {background:#202934;}
QPushButton:focus {border:1px solid #a0caff; background:#2c3d52;}
QPushButton#primary {background:#2463d2; border:1px solid #4384ea; color:white;}
QPushButton#primary:hover {background:#2d71e4;}
QPushButton#primary:pressed {background:#1950ae;}
QPushButton#primary:focus {border:2px solid #c8ddff; padding:7px 14px;}
QPushButton#voiceMode {background:#1b222c;}
QPushButton#voiceMode:checked {background:#1c375c; border:1px solid #5895ec; color:#ebf3ff;}
QPushButton#voiceMode:focus {border:1px solid #dcecff;}
QPushButton#stop {background:#42232b; color:#ffdee2; border-color:#bc4a60;}
QPushButton#stop:hover {background:#852939;}
QPushButton#quiet {color:#94c2ff; background:transparent; border:1px solid transparent; padding:6px 9px;}
QPushButton#quiet:hover,QPushButton#quiet:focus {background:rgba(98,152,219,30); border-color:#6999cf;}
QPushButton#windowButton,QPushButton#closeWindow {background:transparent; border:1px solid transparent; border-radius:5px; min-height:0px; padding:0px;}
QPushButton#windowButton:hover,QPushButton#windowButton:focus {background:#384555;}
QPushButton#closeWindow:hover,QPushButton#closeWindow:focus {background:#b42a39;}
QPushButton#glassMode {padding:3px 9px; background:transparent; color:#c1cedc; border:1px solid #424d5b; border-radius:5px; font-size:12px;}
QPushButton#glassMode:hover,QPushButton#glassMode:focus {background:#2b3748; border-color:#84bafe;}
QPushButton#navigation,QPushButton#navIcon {padding:10px 11px; border-radius:5px; background:transparent; border:1px solid transparent; text-align:left; font-size:13px; color:#cdd6e2; font-weight:500;}
QPushButton#navIcon {padding:9px 6px; text-align:center;}
QPushButton#navigation:hover,QPushButton#navIcon:hover {background:#222d3c;}
QPushButton#navigation:checked,QPushButton#navIcon:checked {background:#223854; color:#fff; font-weight:600;}
QPushButton#navigation:focus,QPushButton#navIcon:focus {border-color:#5d9de9;}
QPushButton:disabled,QPushButton#primary:disabled,QPushButton#stop:disabled,QPushButton#quiet:disabled,QPushButton#voiceMode:disabled,QPushButton#navigation:disabled {color:#8c9aaf; border-color:rgba(130,144,165,40); background:rgba(125,152,220,12);}
QCheckBox {spacing:9px; background:transparent; font-size:13px;}
QCheckBox::indicator {width:15px; height:15px;}
QCheckBox::indicator:checked {border:1px solid #abccff; background:#97c2ff; border-radius:3px;}
QCheckBox::indicator:unchecked {border:1px solid #8191a7; background:#151b24; border-radius:3px;}
QCheckBox::indicator:unchecked:hover,QCheckBox:focus::indicator {border-color:#d2e4ff;}
QCheckBox:disabled {color:#98a4b7;}
QScrollBar:vertical {background:transparent; width:10px; margin:0px;}
QScrollBar:horizontal {background:transparent; height:10px; margin:0px;}
QScrollBar::handle {background:#526071; min-height:25px; min-width:25px; border-radius:4px;}
QScrollBar::add-line,QScrollBar::sub-line {height:0px; width:0px;}
QScrollBar::add-page,QScrollBar::sub-page {background:transparent;}
QMessageBox,QFileDialog,QDialog {background:#1a212c;}
QMenu {background:#232c38; color:white;}
QMenu::item:selected {background:#2454a2;}
QToolTip {background:#f1f5fb; color:#101726; border:none; padding:7px;}
"""
