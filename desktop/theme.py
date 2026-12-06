"""Dark pro-DAW theme (Stage 7 makeover).

One QSS string styled after the reference shots: near-black panels,
orange primary accent, violet secondary, subtle borders, Spotify-like lists.
Applied once from suno_app.main().

Pure-python helpers live here too (no Qt imports) so tests run headless.
"""

import colorsys
import hashlib

ACCENT = "#f97316"
VIOLET = "#8b5cf6"
BG = "#0b0b0e"
PANEL = "#121216"
FIELD = "#17171c"
LINE = "#26262c"

CLIP_COLORS = ["#f97316", "#8b5cf6", "#22c55e", "#38bdf8", "#eab308", "#ec4899"]

SECTION_COLORS = [
    ("chorus", "#ec4899"), ("припев", "#ec4899"), ("drop", "#ec4899"),
    ("verse", "#f97316"), ("куплет", "#f97316"),
    ("intro", "#38bdf8"), ("вступ", "#38bdf8"),
    ("bridge", "#eab308"), ("бридж", "#eab308"),
    ("outro", "#22c55e"), ("fade", "#22c55e"), ("конц", "#22c55e"),
]

def clip_color(tag, k=0):
    """Stable color per section type (chorus/verse/...) or chunk index."""
    t = str(tag or "").lower()
    for key, col in SECTION_COLORS:
        if key in t:
            return col
    return CLIP_COLORS[k % len(CLIP_COLORS)]

def cover_pair(track_id):
    """Two gradient colors derived from the track id (deterministic)."""
    digest = hashlib.sha1(str(track_id).encode()).digest()
    hue = digest[0] / 255.0
    hue2 = (hue + (40 + digest[1] % 60) / 360.0) % 1.0
    cols = list()
    for hh, light in zip((hue, hue2), (45, 28)):
        r, g, b = colorsys.hls_to_rgb(hh, light / 100.0, 0.62)
        cols.append("#{:02x}{:02x}{:02x}".format(int(r * 255), int(g * 255), int(b * 255)))
    return cols

QSS = f"""
QMainWindow, QDialog, QWidget {{ background:{BG}; color:#fafafa; font-size:13px; }}
QSplitter::handle {{ background:{BG}; width:3px; }}

QGroupBox {{
    border:1px solid {LINE}; border-radius:10px; margin-top:12px;
    padding-top:8px; background:{PANEL};
}}
QGroupBox::title {{ subcontrol-origin:margin; left:12px; color:#a1a1aa; font-weight:600; }}

QLineEdit, QPlainTextEdit, QComboBox, QSpinBox {{
    background:{FIELD}; border:1px solid {LINE}; border-radius:8px;
    padding:5px 6px; selection-background-color:{ACCENT};
}}
QLineEdit:focus, QPlainTextEdit:focus {{ border-color:{ACCENT}; }}
QComboBox::drop-down {{ border:none; width:22px; }}
QComboBox QAbstractItemView {{
    background:{FIELD}; border:1px solid {LINE}; selection-background-color:#3f2a12;
}}

QListWidget {{
    background:{FIELD}; border:1px solid {LINE}; border-radius:10px; padding:4px;
}}
QListWidget::item {{ padding:5px; border-radius:8px; }}
QListWidget::item:selected {{ background:#31261a; color:#fff; }}
QListWidget::item:hover {{ background:#1d1d23; }}

QTableWidget {{
    background:{FIELD}; border:1px solid {LINE}; border-radius:8px;
    gridline-color:{LINE};
}}
QHeaderView::section {{
    background:{PANEL}; color:#a1a1aa; border:none; border-bottom:1px solid {LINE};
    padding:5px;
}}

QPushButton {{
    background:#1f1f25; border:1px solid {LINE}; border-radius:8px;
    padding:6px 12px; color:#e4e4e7;
}}
QPushButton:hover {{ border-color:{ACCENT}; color:#fff; }}
QPushButton:pressed {{ background:#27272d; }}
QPushButton:disabled {{ color:#52525b; border-color:{LINE}; }}
QPushButton#primary {{
    background:{ACCENT}; color:#fff; font-weight:800; border:none;
    padding:12px; border-radius:10px;
}}
QPushButton#primary:hover {{ background:#fb923c; }}
QPushButton#drop {{ color:#ef4444; }}
QPushButton#drop:hover {{ border-color:#ef4444; }}
QPushButton#ghost {{ background:transparent; border:1px solid {LINE}; }}

QLabel#muted {{ color:#71717a; font-size:11px; }}
QLabel#head {{ font-size:15px; font-weight:800; }}

QCheckBox {{ spacing:7px; }}
QCheckBox::indicator {{
    width:16px; height:16px; border-radius:4px;
    border:1px solid {LINE}; background:{FIELD};
}}
QCheckBox::indicator:checked {{ background:{ACCENT}; border-color:{ACCENT}; }}

QSlider::groove:horizontal {{ height:6px; background:{LINE}; border-radius:3px; }}
QSlider::handle:horizontal {{
    width:14px; margin:-5px 0; border-radius:7px; background:{ACCENT};
}}
QSlider::groove:vertical {{ width:6px; background:{LINE}; border-radius:3px; }}
QSlider::handle:vertical {{
    height:14px; margin:0 -5px; border-radius:7px; background:{ACCENT};
}}

QProgressBar {{
    background:{FIELD}; border:1px solid {LINE}; border-radius:6px;
    text-align:center; color:#a1a1aa;
}}
QProgressBar::chunk {{ background:{ACCENT}; border-radius:5px; }}

QScrollBar:vertical {{ background:transparent; width:10px; margin:2px; }}
QScrollBar::handle:vertical {{ background:#2e2e35; border-radius:5px; min-height:30px; }}
QScrollBar::handle:vertical:hover {{ background:#3f3f47; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height:0; width:0; }}
QScrollBar:horizontal {{ background:transparent; height:10px; margin:2px; }}
QScrollBar::handle:horizontal {{ background:#2e2e35; border-radius:5px; min-width:30px; }}

QToolTip {{
    background:{FIELD}; color:#e4e4e7; border:1px solid {LINE};
    border-radius:6px; padding:4px;
}}
"""
