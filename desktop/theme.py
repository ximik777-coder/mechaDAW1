"""Warm Kenny Pro theme.

Graphite + amber palette styled after the PRO STUDIO PACK mockups:
graphite panels, amber primary accent, emerald OK states, coral danger.
Applied once from suno_app.main() via apply_theme().

Pure-python helpers live here too (no Qt imports) so tests run headless.
"""

import colorsys
import hashlib

BG = "#121417"
BG_ALT = "#171A1F"
PANEL = "#1D2127"
FIELD = "#14171C"
LINE = "#2A2F38"
TEXT = "#DCE1E8"
MUTED = "#848D9A"
ACCENT = "#E06D2B"
ORANGE_HI = "#F28444"
EMERALD = "#34B37A"
EMERALD_HI = "#4CC990"
DANGER = "#D94854"
VIOLET = "#8B78C6"

CLIP_COLORS = [EMERALD, "#5D9BD3", "#9B78C8", ACCENT, "#C6A15B", "#58A6A0"]

SECTION_COLORS = [
    ("chorus", "#9B78C8"), ("припев", "#9B78C8"), ("drop", ACCENT),
    ("verse", EMERALD), ("куплет", EMERALD),
    ("intro", "#5D9BD3"), ("вступ", "#5D9BD3"),
    ("build", "#C6A15B"), ("bridge", "#C6A15B"), ("бридж", "#C6A15B"),
    ("outro", EMERALD), ("fade", EMERALD), ("конц", EMERALD),
]


def clip_color(tag, k=0):
    """Stable section palette; falls back to clip index."""
    value = str(tag or "").lower()
    for key, color in SECTION_COLORS:
        if key in value:
            return color
    return CLIP_COLORS[int(k) % len(CLIP_COLORS)]


def cover_pair(track_id):
    """Deterministic pair of muted cover-gradient colors."""
    digest = hashlib.sha1(str(track_id).encode("utf-8")).digest()
    hue = digest[0] / 255.0
    hue2 = (hue + (40 + digest[1] % 60) / 360.0) % 1.0
    result = []
    for h, light in zip((hue, hue2), (45, 28)):
        r, g, b = colorsys.hls_to_rgb(h, light / 100.0, 0.62)
        result.append("#{:02x}{:02x}{:02x}".format(
            int(r * 255), int(g * 255), int(b * 255)))
    return result


QSS = f"""
QMainWindow, QDialog, QWidget {{
    background:{BG}; color:{TEXT}; font-size:12px;
}}
QSplitter::handle {{ background:{LINE}; width:2px; }}
QGroupBox {{
    border:1px solid {LINE}; border-radius:8px; margin-top:14px;
    padding:10px 8px 8px; background:{PANEL};
}}
QGroupBox::title {{ subcontrol-origin:margin; left:12px; color:{ACCENT}; font-weight:700; }}
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox {{
    background:{FIELD}; border:1px solid {LINE}; border-radius:6px;
    padding:6px; selection-background-color:{ACCENT}; color:{TEXT};
}}
QLineEdit:focus, QPlainTextEdit:focus {{ border:1px solid {ORANGE_HI}; }}
QComboBox::drop-down {{ border:0; width:22px; }}
QComboBox QAbstractItemView {{
    background:{FIELD}; border:1px solid {LINE}; selection-background-color:#49301f;
}}
QListWidget, QTableWidget {{
    background:{FIELD}; border:1px solid {LINE}; border-radius:7px;
    gridline-color:{LINE}; alternate-background-color:{BG_ALT};
}}
QListWidget::item {{
    padding:8px 10px; border-radius:5px; border-bottom:1px solid {LINE};
    border-left:3px solid transparent;
}}
QListWidget::item:selected {{ background:#34271f; color:{TEXT}; border-left:3px solid {ACCENT}; }}
QListWidget::item:hover {{ background:#232830; }}
QTabWidget::pane {{ border:1px solid {LINE}; border-radius:7px; background:{BG}; top:-1px; }}
QTabBar::tab {{
    background:{PANEL}; color:{MUTED}; padding:8px 18px; margin-right:3px;
    border:1px solid {LINE}; border-bottom:0;
    border-top-left-radius:7px; border-top-right-radius:7px;
    font-weight:600;
}}
QTabBar::tab:selected {{ background:{BG_ALT}; color:{TEXT}; border-bottom:2px solid {ACCENT}; }}
QTabBar::tab:hover {{ color:{TEXT}; }}
QSplitter::handle {{ background:{LINE}; width:2px; }}
QSplitter::handle:hover {{ background:{ACCENT}; }}
QProgressBar {{
    background:{FIELD}; border:1px solid {LINE}; border-radius:6px;
    text-align:center; color:{TEXT};
}}
QProgressBar::chunk {{ background:{ACCENT}; border-radius:5px; }}
QHeaderView::section {{
    background:{PANEL}; color:{MUTED}; border:0; border-bottom:1px solid {LINE};
    padding:7px; font-weight:600;
}}
QPushButton {{
    background:#252A31; border:1px solid {LINE}; border-radius:6px;
    padding:7px 11px; color:{TEXT};
}}
QPushButton:hover {{ border-color:{ORANGE_HI}; }}
QPushButton:pressed {{ background:#30353d; }}
QPushButton:disabled {{ color:#555e69; border-color:{LINE}; }}
QPushButton#primary {{
    background:{ACCENT}; color:#fff; font-weight:700; border:0; padding:9px 14px;
}}
QPushButton#primary:hover {{ background:{ORANGE_HI}; }}
QPushButton#danger {{ background:{DANGER}; color:#fff; border:0; font-weight:700; }}
QPushButton#danger:hover {{ background:#E65B66; }}
QPushButton#drop {{ color:{DANGER}; }}
QPushButton#drop:hover {{ border-color:{DANGER}; }}
QPushButton#ghost {{ background:transparent; border:1px solid {LINE}; }}
QLabel#muted {{ color:{MUTED}; font-size:10px; }}
QLabel#head {{ color:{TEXT}; font-size:14px; font-weight:700; }}
QCheckBox {{ spacing:7px; color:{TEXT}; }}
QCheckBox::indicator {{
    width:15px; height:15px; border-radius:4px; border:1px solid {LINE}; background:{FIELD};
}}
QCheckBox::indicator:checked {{ background:{ACCENT}; border-color:{ACCENT}; }}
QSlider::groove:horizontal {{ height:5px; background:{LINE}; border-radius:2px; }}
QSlider::handle:horizontal {{
    width:13px; margin:-5px 0; border-radius:6px; background:{ORANGE_HI};
}}
QSlider::groove:vertical {{ width:5px; background:{LINE}; border-radius:2px; }}
QSlider::handle:vertical {{ height:13px; margin:0 -5px; border-radius:6px; background:{ORANGE_HI}; }}
QProgressBar {{
    background:{FIELD}; border:1px solid {LINE}; border-radius:5px;
    text-align:center; color:{MUTED};
}}
QProgressBar::chunk {{ background:{EMERALD}; border-radius:4px; }}
QMenu {{ background:{PANEL}; color:{TEXT}; border:1px solid {LINE}; padding:4px; }}
QMenu::item {{ padding:6px 24px 6px 18px; border-radius:4px; }}
QMenu::item:selected {{ background:#3a2a20; color:{ORANGE_HI}; }}
QToolTip {{ background:{FIELD}; color:{TEXT}; border:1px solid {LINE}; padding:5px; }}
QScrollBar:vertical {{ background:transparent; width:9px; margin:2px; }}
QScrollBar::handle:vertical {{ background:#3a414b; border-radius:4px; min-height:24px; }}
QScrollBar::handle:vertical:hover {{ background:#515b68; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height:0; width:0; }}
QScrollBar:horizontal {{ background:transparent; height:9px; margin:2px; }}
QScrollBar::handle:horizontal {{ background:#3a414b; border-radius:4px; min-width:24px; }}
"""


def apply_theme(app):
    app.setStyleSheet(QSS)
