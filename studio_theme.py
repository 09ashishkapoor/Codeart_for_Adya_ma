"""Dark theme for the ASCII Reel Studio Qt front-end."""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette

from studio_gui_logic import (
    ACCENT, ACCENT_FG, ACCENT_HOVER, BG, BORDER, FIELD, MUTED, PANEL, TEXT,
)

# Spin boxes, check boxes and combo arrows are deliberately left to Fusion +
# palette: styling them with QSS drops their native indicators.
STYLESHEET = f"""
QWidget {{ font-family:"Segoe UI"; font-size:13px; }}
QMainWindow, QDialog {{ background:{BG}; }}
QLabel#title {{ font-size:19px; font-weight:700; }}
QLabel#muted {{ color:{MUTED}; }}
QLabel#preview {{ border:1px solid {BORDER}; border-radius:12px; background:#0b0b0f;
                 color:{MUTED}; font-size:15px; }}
QGroupBox {{ background:{PANEL}; border:1px solid {BORDER}; border-radius:12px;
            margin-top:20px; padding-top:6px; font-weight:700; }}
QGroupBox::title {{ subcontrol-origin:margin; left:4px; top:2px; color:{MUTED}; }}
QGroupBox QWidget {{ font-weight:400; }}
QLineEdit, QPlainTextEdit, QListWidget {{ background:{FIELD}; border:1px solid {BORDER};
    border-radius:8px; padding:6px 8px; selection-background-color:{ACCENT};
    selection-color:{ACCENT_FG}; }}
QLineEdit:focus, QPlainTextEdit:focus, QListWidget:focus {{ border-color:{ACCENT}; }}
QPushButton {{ background:{FIELD}; border:1px solid {BORDER}; border-radius:8px;
              padding:7px 10px; }}
QPushButton:hover {{ border-color:{MUTED}; }}
QPushButton:focus {{ border-color:{ACCENT}; }}
QPushButton:checked {{ background:{ACCENT}; color:{ACCENT_FG}; border-color:{ACCENT}; }}
QPushButton:disabled {{ color:#5c5965; }}
QPushButton#chip {{ padding:4px 6px; font-size:12px; }}
QToolButton#card {{ background:{FIELD}; border:2px solid {BORDER}; border-radius:10px;
                    padding:4px 2px 5px 2px; font-size:12px; }}
QToolButton#card:hover {{ border-color:{MUTED}; }}
QToolButton#card:focus {{ border-color:{ACCENT_HOVER}; }}
QToolButton#card:checked {{ border-color:{ACCENT}; color:{ACCENT}; font-weight:700; }}
QPushButton#primary {{ background:{ACCENT}; color:{ACCENT_FG}; font-weight:800;
                      font-size:15px; padding:10px 22px; border-color:{ACCENT}; }}
QPushButton#primary:hover {{ background:{ACCENT_HOVER}; }}
QPushButton#primary:disabled {{ background:{BORDER}; color:{MUTED}; border-color:{BORDER}; }}
QProgressBar {{ background:{FIELD}; border:none; border-radius:4px; max-height:8px; }}
QProgressBar::chunk {{ background:{ACCENT}; border-radius:4px; }}
QScrollArea, QScrollArea > QWidget#qt_scrollarea_viewport,
QWidget#scrollBody {{ background:transparent; border:none; }}
QScrollBar:vertical {{ background:transparent; width:10px; margin:0; }}
QScrollBar::handle:vertical {{ background:{BORDER}; border-radius:5px; min-height:32px; }}
QScrollBar::handle:vertical:hover {{ background:{MUTED}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}
"""


def apply_theme(app):
    """Use one palette regardless of the desktop's light/dark setting."""
    app.setStyle("Fusion")
    palette = QPalette()
    for role, color in (
        (QPalette.Window, BG), (QPalette.WindowText, TEXT), (QPalette.Base, FIELD),
        (QPalette.AlternateBase, PANEL), (QPalette.Text, TEXT), (QPalette.Button, FIELD),
        (QPalette.ButtonText, TEXT), (QPalette.ToolTipBase, PANEL),
        (QPalette.ToolTipText, TEXT), (QPalette.PlaceholderText, MUTED),
        (QPalette.Highlight, ACCENT), (QPalette.HighlightedText, ACCENT_FG),
    ):
        palette.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        palette.setColor(QPalette.Disabled, role, QColor("#5c5965"))
    app.setPalette(palette)
    # Fusion's unchecked box is nearly invisible on a dark window.
    check = QPalette(palette)
    check.setColor(QPalette.Base, QColor("#4a4856"))
    app.setPalette(check, "QCheckBox")
    app.setStyleSheet(STYLESHEET)
