"""Ночной горизонт v2.2 theme - Obsidian Carbon + Brushed Gold & Emerald (Stage 29).

Skin-first QSS redesign agreed for the MechaDAW look: deep graphite layers
(#141414 / #1c1c1c / #232323), amber primary accent (#f59e0b), emerald OK
states (#34b37a). Applied once from suno_app.main() via apply_theme().

Pure-python helpers live here too (no Qt imports) so tests run headless.
"""

import colorsys
import hashlib

BG = "#0D0F12"
BG_ALT = "#111419"
PANEL = "#14171D"
FIELD = "#0F1216"
LINE = "#232832"
TEXT = "#E7E9EE"
MUTED = "#8A93A3"
ACCENT = "#F5A623"
ORANGE_HI = "#FFB84D"
EMERALD = "#10B981"
EMERALD_HI = "#34D399"
WARN = "#F59E0B"
DANGER = "#EF4444"
VIOLET = "#9B7BE0"
TEAL = "#14B8A6"
STEEL = "#5B84B1"

CLIP_COLORS = [EMERALD, STEEL, VIOLET, ACCENT, TEAL, "#C6A15B"]

# Stage 29 "Ночной горизонт v2.2": intro teal, verse emerald, chorus purple,
# bridge warm amber, outro steel blue.
SECTION_COLORS = [
    ("pre-chorus", "#C6A15B"), ("пред", "#C6A15B"),
    ("chorus", VIOLET), ("припев", VIOLET), ("drop", ACCENT),
    ("verse", EMERALD), ("куплет", EMERALD),
    ("intro", TEAL), ("интро", TEAL), ("вступ", TEAL),
    ("build", "#C6A15B"), ("bridge", WARN), ("бридж", WARN),
    ("outro", STEEL), ("аутро", STEEL), ("fade", STEEL), ("конц", STEEL),
]

AUDIO_BADGE = "48 kHz / 32-bit Float • WASAPI"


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
    background:{FIELD}; border:1px solid {LINE}; selection-background-color:#3a2a0c;
}}
QListWidget, QTableWidget {{
    background:{FIELD}; border:1px solid {LINE}; border-radius:7px;
    gridline-color:{LINE}; alternate-background-color:{BG_ALT};
}}
QListWidget::item {{
    padding:8px 10px; border-radius:5px; border-bottom:1px solid {LINE};
    border-left:3px solid transparent;
}}
QListWidget::item:selected {{ background:#2a2210; color:{TEXT}; border-left:3px solid {ACCENT}; }}
QListWidget::item:hover {{ background:#1a1e26; }}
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
QHeaderView::section {{
    background:{PANEL}; color:{MUTED}; border:0; border-bottom:1px solid {LINE};
    padding:7px; font-weight:600;
}}
QPushButton {{
    background:#181C23; border:1px solid {LINE}; border-radius:6px;
    padding:7px 11px; color:{TEXT};
}}
QPushButton:hover {{ border-color:{ORANGE_HI}; }}
QPushButton:pressed {{ background:#222832; }}
QPushButton:disabled {{ color:#5a5a5a; border-color:{LINE}; }}
QPushButton#primary {{
    background:qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {ACCENT}, stop:1 {ORANGE_HI});
    color:{BG}; font-weight:800; border:0; padding:10px 14px; border-radius:7px;
}}
QPushButton#primary:hover {{ background:{ORANGE_HI}; }}
QPushButton#primary:disabled {{ background:#3a3222; color:{MUTED}; }}
QFrame#card {{ background:{PANEL}; border:1px solid {LINE}; border-radius:8px; }}
QLabel#cardTitle {{ color:{ORANGE_HI}; font-weight:700; font-size:11px; letter-spacing:1px; }}
QLabel#pill {{
    background:{FIELD}; border:1px solid {LINE}; border-radius:10px;
    padding:3px 9px; color:{TEXT}; font-size:11px;
}}
QLabel#pillOk {{
    background:#0b2a20; border:1px solid {EMERALD}; border-radius:10px;
    padding:3px 9px; color:{EMERALD_HI}; font-size:11px; font-weight:700;
}}
QLabel#pillWarn {{
    background:#2e1d08; border:1px solid {WARN}; border-radius:10px;
    padding:3px 9px; color:{WARN}; font-size:11px; font-weight:700;
}}
QLabel#pillBad {{
    background:#2c1010; border:1px solid {DANGER}; border-radius:10px;
    padding:3px 9px; color:{DANGER}; font-size:11px; font-weight:700;
}}
QLabel#brand {{ color:{ORANGE_HI}; font-size:15px; font-weight:800; }}
QPushButton#chip {{
    background:{FIELD}; border:1px solid {LINE}; border-radius:11px;
    padding:3px 10px; color:{MUTED}; font-size:11px;
}}
QPushButton#chip:hover {{ color:{ORANGE_HI}; border-color:{ACCENT}; }}
QPushButton#mute:checked {{ background:{WARN}; color:{BG}; border:0; font-weight:800; }}
QPushButton#solo:checked {{ background:{EMERALD}; color:{BG}; border:0; font-weight:800; }}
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
QMenu::item:selected {{ background:#3d2e10; color:{ORANGE_HI}; }}
QToolTip {{ background:{FIELD}; color:{TEXT}; border:1px solid {LINE}; padding:5px; }}
QScrollBar:vertical {{ background:transparent; width:9px; margin:2px; }}
QScrollBar::handle:vertical {{ background:#2c3340; border-radius:4px; min-height:24px; }}
QScrollBar::handle:vertical:hover {{ background:#555555; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height:0; width:0; }}
QScrollBar:horizontal {{ background:transparent; height:9px; margin:2px; }}
QScrollBar::handle:horizontal {{ background:#2c3340; border-radius:4px; min-width:24px; }}
"""


def apply_theme(app):
    app.setStyleSheet(QSS)
