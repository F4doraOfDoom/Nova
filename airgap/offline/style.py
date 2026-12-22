"""Local stylesheet. All controls remain usable without network resources."""

STYLE = """
QWidget#panel, QWidget#canvas {background: #f4f7f7;}
QWidget {color: #172b35; font-size: 14px;}
QLabel {background: transparent;}
QLabel#brand {font-size: 23px; font-weight: 700; letter-spacing: -0.6px;}
QLabel#edition {color: #2b706a; font-weight: 600; font-size: 12px; letter-spacing: 1px;}
QLabel#version {color: #46616b; font-size: 13px;}
QLabel#small {color: #516671; font-size: 13px;}
QLabel#label {color: #1e3643; font-weight: 600;}
QLabel#headline {color: #142e3a; font-weight: 700; font-size: 21px;}
QLabel#note {background: #e4f3ef; border-radius: 8px; padding: 11px 14px; color: #155b52;}
QLabel#error {background: #fff0eb; border-radius: 8px; padding: 10px 12px; color: #922f1b;}
QLabel#status {color: #215851; font-weight: 600;}
QTabWidget::pane {border: 1px solid #d6e1e3; background: white; border-radius: 10px; top: -1px;}
QTabBar::tab {padding: 11px 21px; background: transparent; color: #536974; border-bottom: 3px solid transparent; font-weight: 600;}
QTabBar::tab:selected {color: #09685f; border-bottom-color: #09796e;}
QTabBar::tab:hover {color: #074841; background: #e5edee;}
QTabBar::tab:disabled {color: #899da2;}
QWidget#page {background: white; border-radius: 10px;}
QLineEdit, QPlainTextEdit, QComboBox {
  background: white; color: #122731; border: 1px solid #b9cacc; border-radius: 6px;
  padding: 8px 10px; selection-background-color: #09786b; selection-color: white;
}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {border: 1px solid #087c73; background: #fbfefd;}
QLineEdit:disabled, QPlainTextEdit:disabled, QComboBox:disabled {color: #607782; background: #eef3f3;}
QPlainTextEdit#log {font-size: 13px; background: #f5f8f9; border-color: #dfe8e9; color: #243e49;}
QComboBox QAbstractItemView {background: white; selection-color: white; selection-background-color: #0b766b; outline: none;}
QComboBox QLineEdit {border: none; padding: 0px; background: transparent;}

QPushButton {
  border: 1px solid #c2d1d4; background: white; padding: 8px 16px; border-radius: 7px;
  color: #17444a; font-weight: 600; min-height: 18px;
}
QPushButton:hover {background: #edf7f5; border-color: #72aa9f;}
QPushButton:pressed {background: #daeae7;}
QPushButton:focus {border: 2px solid #079388; padding: 7px 15px;}
QPushButton#primary {background: #076e63; border-color: #076e63; color: white;}
QPushButton#primary:hover {background: #05554e;}
QPushButton#primary:focus {border-color: #032e2c;}
QPushButton#stop {background: #ffede7; color: #992e1e; border-color: #f2b9ad;}
QPushButton#stop:hover {background: #ffdfd6;}
QPushButton:disabled, QPushButton#primary:disabled, QPushButton#stop:disabled {
  color: #879ba0; border-color: #e1e8e9; background: #eef2f2;
}
QPushButton#quiet {color: #226b65; background: transparent; border: 0px; padding: 5px 7px;}
QPushButton#quiet:hover, QPushButton#quiet:focus {background: #e5f3f0;}
QCheckBox {spacing: 9px; background: transparent;}
QCheckBox::indicator:unchecked {width: 13px; height: 13px; border: 1px solid #73918e; border-radius: 3px; background: white;}
QCheckBox::indicator:unchecked:hover {border-color: #06695d; background: #eaf5f1;}

QMessageBox {background: white;}
QToolTip {background: #103139; color: white; border: none; padding: 6px;}
"""
