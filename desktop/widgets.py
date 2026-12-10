"""DAW widgets for the PySide6 shell (Stage 3).

TimelineWidget - chunk clips with waveforms + bar grid + transport cursor.
MixerPanel     - per-chunk gain faders, applied via Constructor rebuild.
Gauge          - circular arc gauge for the GPU dashboard.
GpuDashboard   - gauges + engine/process table with Restart/Terminate.

All widgets talk to the backend only through the MainWindow's StudioClient,
passed in as `app`.
"""

import math
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (QColor, QLinearGradient, QFont, QPainter, QPen,
                           QPolygonF)
from PySide6.QtWidgets import (QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QSlider, QStyle, QStyledItemDelegate,
                               QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from theme import ACCENT, VIOLET, clip_color, cover_pair  # noqa: F401

try:
    from widgets_kenny import ArcGaugeWidget as _ArcGauge
except Exception:  # widgets_kenny unavailable -> keep classic Gauge
    _ArcGauge = None

import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
from eq import gain_curve  # noqa: E402

RULER_L = 46
RULER_H = 16


def _fmt_mmss(s):
    s = max(0, int(s))
    return f"{s // 60}:{s % 60:02d}"


class TimelineWidget(QWidget):
    """DAW timeline: waveform clips per chunk, BPM bar grid, play cursor."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.tl = None
        self.pos_s = 0.0
        self.setMinimumHeight(130)
        self.setMinimumWidth(220)
        self.on_play_chunk = None
        self.on_seek = None
        self.setToolTip("Таймлайн кусков • клик = перемотка • двойной клик = слушать кусок")

    def set_data(self, tl):
        self.tl = tl
        self.update()

    def set_position(self, seconds):
        self.pos_s = float(seconds)
        self.update()

    def _geom(self):
        dur = (self.tl or {}).get("duration") or 0.0
        w = self.width() - RULER_L - 8
        return dur, (lambda t: RULER_L + w * (t / dur) if dur > 0 else RULER_L)

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0e0e12"))
        if not self.tl or not self.tl.get("chunks"):
            self._paint_empty(p)
            return
        dur, x = self._geom()
        bpm = float(self.tl.get("bpm") or 120)
        bar_s = 4.0 * 60.0 / max(30.0, bpm)
        w, h = self.width(), self.height()

        p.setPen(QPen(QColor("#27272a"), 1))
        p.drawLine(RULER_L, RULER_H, w - 4, RULER_H)

        bar_px = x(bar_s) - x(0)
        step = 1 if bar_px >= 26 else (4 if bar_px >= 7 else 16)
        p.setFont(QFont("Segoe UI", 7))
        for i, t in enumerate(frange(0.0, dur + bar_s, bar_s)):
            if i % step:
                continue
            gx = x(t)
            p.setPen(QPen(QColor("#1c1c22"), 1))
            p.drawLine(int(gx), RULER_H, int(gx), h - 14)
            p.setPen(QColor("#52525b"))
            p.drawText(QRectF(0, 0, RULER_L - 4, RULER_H), Qt.AlignRight | Qt.AlignVCenter,
                       _fmt_mmss(t))
            p.drawText(QRectF(gx + 2, 0, 60, RULER_H), Qt.AlignLeft | Qt.AlignVCenter,
                       f"{i + 1}.{i % 4 + 1}" if step == 1 else f"{i + 1}")

        mid_y = (RULER_H + h - 14) / 2.0
        for k, c in enumerate(self.tl["chunks"]):
            x0, x1 = x(c["start"]), x(c["start"] + c["dur"])
            if x1 - x0 < 2:
                continue
            base = clip_color(c.get("tag"), k)
            clip = QRectF(x0 + 1, RULER_H + 3, x1 - x0 - 2, h - 14 - RULER_H - 6)
            col = QColor(base)
            col.setAlpha(46)
            p.setPen(QPen(QColor(base), 1))
            p.setBrush(col)
            p.drawRoundedRect(clip, 4, 4)

            peaks = c.get("peaks") or []
            if peaks and clip.width() > 4:
                amp = clip.height() / 2.0 - 2
                bw = clip.width() / len(peaks)
                top, bot = QPolygonF(), QPolygonF()
                for i, v in enumerate(peaks):
                    px = clip.left() + i * bw
                    top.append(QPointF(px, mid_y - amp * float(v)))
                    bot.append(QPointF(px, mid_y + amp * float(v)))
                poly = QPolygonF(top)
                for pt in reversed(bot):
                    poly.append(pt)
                p.setBrush(QColor(base))
                p.setPen(Qt.NoPen)
                p.drawPolygon(poly)

            self._paint_marker(p, clip, c.get("tag", f"Кусок {c.get('chunk')}"), base)

        cx = x(min(self.pos_s, dur))
        p.setPen(QPen(QColor("#ef4444"), 2))
        p.drawLine(int(cx), RULER_H, int(cx), h - 14)

    def _paint_marker(self, p, clip, text, color):
        """Section-name chip on the clip, like DAW arrangement markers."""
        if clip.width() < 30 or not text:
            return
        p.setFont(QFont("Segoe UI", 7, QFont.Bold))
        metrics = p.fontMetrics()
        tw = min(clip.width() - 8, metrics.horizontalAdvance(text) + 12)
        chip = QRectF(clip.left() + 4, clip.top() + 3, tw, 14)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        p.drawRoundedRect(chip, 5, 5)
        p.setPen(QColor("#0b0b0e"))
        p.drawText(chip, Qt.AlignCenter, metrics.elidedText(text, Qt.ElideRight, int(chip.width()) - 8))

    def _paint_empty(self, p):
        """Idle DAW grid so the arrange area never looks dead."""
        w, h = self.width(), self.height()
        p.setPen(QPen(QColor("#1a1a20"), 1))
        step = 64
        gx = RULER_L
        while gx < w - 4:
            p.drawLine(gx, RULER_H, gx, h - 14)
            gx += step
        gy = RULER_H
        while gy < h - 14:
            p.drawLine(RULER_L, gy, w - 4, gy)
            gy += 36
        p.setPen(QColor("#52525b"))
        p.setFont(QFont("Segoe UI", 9))
        p.drawText(self.rect(), Qt.AlignCenter, "DAW пуст — сгенерируй трек или выбери его в библиотеке")

    def _time_at(self, mx):
        dur, x = self._geom()
        if dur <= 0:
            return 0.0
        frac = (mx - RULER_L) / max(1.0, self.width() - RULER_L - 8)
        return max(0.0, min(dur, frac * dur))

    def mousePressEvent(self, ev):
        if self.on_seek and self.tl:
            self.on_seek(self._time_at(ev.position().x()))

    def mouseDoubleClickEvent(self, ev):
        if not (self.tl and self.on_play_chunk):
            return
        t = self._time_at(ev.position().x())
        for c in self.tl["chunks"]:
            if c["start"] <= t <= c["start"] + c["dur"]:
                self.on_play_chunk(c.get("url", ""))
                return


def frange(a, b, step):
    out, t, i = list(), a, 0
    while t <= b and i < 100000:
        out.append(t)
        t = a + (i + 1) * step
        i += 1
    return out


class TrackDelegate(QStyledItemDelegate):
    """Spotify-like library row: gradient cover + title + subtitle + heart."""

    def paint(self, painter, option, index):
        meta = index.data(Qt.UserRole)
        if not isinstance(meta, dict):
            meta = {}
        p = painter
        p.save()
        rect = option.rect.adjusted(2, 2, -2, -2)
        if option.state & QStyle.State_Selected:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#31261a"))
            p.drawRoundedRect(rect, 8, 8)
        elif option.state & QStyle.State_MouseOver:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#1d1d23"))
            p.drawRoundedRect(rect, 8, 8)
        c1, c2 = cover_pair(meta.get("id", ""))
        cov = QRectF(rect.left() + 4, rect.top() + 6, rect.height() - 12, rect.height() - 12)
        grad = QLinearGradient(cov.topLeft(), cov.bottomRight())
        grad.setColorAt(0.0, QColor(c1))
        grad.setColorAt(1.0, QColor(c2))
        p.setPen(QPen(QColor("#27272a"), 1))
        p.setBrush(grad)
        p.drawRoundedRect(cov, 6, 6)
        p.setPen(QColor(255, 255, 255, 210))
        p.setFont(QFont("Segoe UI Emoji", int(cov.height() * 0.34)))
        p.drawText(cov, Qt.AlignCenter, "♪")
        tx = cov.right() + 10
        title = QRectF(tx, rect.top() + 6, rect.width() - tx - (22 if meta.get("liked") else 8), 18)
        p.setPen(QColor("#fafafa"))
        p.setFont(QFont("Segoe UI", 10, QFont.Bold))
        p.drawText(title, Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(str(meta.get("title", "")), Qt.ElideRight, int(title.width())))
        sub = QRectF(tx, rect.top() + 24, rect.width() - tx - 8, 16)
        p.setPen(QColor("#71717a"))
        p.setFont(QFont("Segoe UI", 8))
        p.drawText(sub, Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(str(meta.get("sub", "")), Qt.ElideRight, int(sub.width())))
        if meta.get("liked"):
            p.setPen(QColor("#ec4899"))
            p.setFont(QFont("Segoe UI", 12))
            p.drawText(QRectF(rect.right() - 22, rect.top() + 8, 18, 18), Qt.AlignCenter, "♥")
        p.restore()

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), 52)


class SpectrumView(QWidget):
    """Log-frequency spectrum snapshot of the final master (EQ-display look)."""

    def __init__(self):
        super().__init__()
        self.bands = []
        self.setMinimumHeight(64)

    def set_bands(self, bands):
        self.bands = list(bands or [])
        self.update()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0e0e12"))
        if not self.bands:
            p.setPen(QColor("#52525b"))
            p.drawText(self.rect(), Qt.AlignCenter, "спектр появится после генерации")
            return
        n = len(self.bands)
        bw = (self.width() - 8) / n
        h = self.height() - 10
        for i, v in enumerate(self.bands):
            bh = max(2.0, h * float(v))
            hue = 0.08 - 0.08 * (i / max(1, n - 1))
            col = QColor.fromHslF(max(0.02, hue) % 1.0, 0.72, 0.55)
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(4 + i * bw + 1, h - bh + 4, max(2.0, bw - 2), bh), 2, 2)


class MixerPanel(QWidget):
    """Per-chunk gain faders; gains are baked in by a Constructor rebuild."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.sliders = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        t = QLabel("🎚 Микшер кусков")
        t.setObjectName("head")
        t.setStyleSheet("color:#38bdf8;")
        head.addWidget(t)
        head.addStretch(1)
        rst = QPushButton("1.0")
        rst.setFixedWidth(34)
        rst.setToolTip("Сбросить фейдеры")
        rst.clicked.connect(self.reset)
        head.addWidget(rst)
        lay.addLayout(head)
        self.row = QHBoxLayout()
        lay.addLayout(self.row, 1)
        self.apply_btn = QPushButton("🎛 Применить (пересобрать)")
        self.apply_btn.clicked.connect(self.apply)
        lay.addWidget(self.apply_btn)
        hint = QLabel("Фейдер = громкость куска в новой версии (1.0 = как есть)")
        hint.setObjectName("muted")
        lay.addWidget(hint)

    def load(self, chunks):
        while self.row.count():
            it = self.row.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.sliders = {}
        for c in (chunks or []):
            cell = QVBoxLayout()
            lab = QLabel(c.get("tag", f"Кусок {c.get('chunk')}"))
            lab.setObjectName("muted")
            lab.setFixedWidth(64)
            lab.setAlignment(Qt.AlignHCenter)
            s = QSlider(Qt.Vertical)
            s.setRange(0, 200)
            s.setValue(100)
            s.setInvertedAppearance(False)
            val = QLabel("1.00")
            val.setAlignment(Qt.AlignHCenter)
            s.valueChanged.connect(lambda v, l=val: l.setText(f"{v / 100:.2f}"))
            cell.addWidget(s, 1)
            cell.addWidget(val)
            cell.addWidget(lab)
            wrap = QWidget()
            wrap.setLayout(cell)
            wrap.setFixedWidth(72)
            self.row.addWidget(wrap)
            self.sliders[int(c["chunk"])] = s
        self.apply_btn.setVisible(bool(self.sliders))

    def reset(self):
        for s in self.sliders.values():
            s.setValue(100)

    def gains(self):
        return {n: s.value() / 100.0 for n, s in self.sliders.items()}

    def apply(self):
        self.app.apply_gains(self.gains())


class Gauge(QWidget):
    """Circular arc gauge for the GPU dashboard."""

    def __init__(self, title, unit="%"):
        super().__init__()
        self.title = title
        self.unit = unit
        self.pct = -1.0
        self.text = "n/a"
        self.color = QColor(ACCENT)
        self.setMinimumSize(96, 96)
        self.setMinimumHeight(110)

    def set_value(self, pct, text=None):
        self.pct = -1.0 if pct is None else max(0.0, min(100.0, float(pct)))
        self.text = "n/a" if pct is None else (text if text is not None else f"{self.pct:.0f}")
        self.color = QColor("#22c55e" if self.pct < 60 else "#eab308" if self.pct < 85 else "#ef4444") \
            if self.pct >= 0 else QColor("#52525b")
        self.update()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        side = min(self.width(), self.height()) - 8
        r = QRectF((self.width() - side) / 2.0, (self.height() - side) / 2.0 + 4, side, side)
        start, span = 225 * 16, -270 * 16
        pen = QPen(QColor("#27272a"), 7, Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(r, start, span)
        if self.pct >= 0:
            pen.setColor(self.color)
            p.setPen(pen)
            p.drawArc(r, start, int(span * self.pct / 100.0))
        p.setPen(QColor("#fafafa"))
        p.setFont(QFont("Segoe UI", 11, QFont.Bold))
        p.drawText(r.adjusted(0, 6, 0, 6), Qt.AlignCenter, f"{self.text}{self.unit}")
        p.setPen(QColor("#a1a1aa"))
        p.setFont(QFont("Segoe UI", 8))
        p.drawText(QRectF(0, 2, self.width(), 14), Qt.AlignHCenter | Qt.AlignTop, self.title)


class GpuDashboard(QWidget):
    """Gold-style compute dashboard: gauges + engine/process table."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setWindowTitle("GPU Compute Dashboard — Suno Local")
        self.setWindowFlags(Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint
                            | Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint)
        self.resize(760, 560)
        lay = QVBoxLayout(self)
        grow = QHBoxLayout()
        g_cls = _ArcGauge or Gauge
        self.g_gpu = g_cls("GPU", "%")
        self.g_vram = g_cls("VRAM", "%")
        self.g_temp = g_cls("Temp", "°C")
        self.g_pow = g_cls("Power", "W")
        for g in (self.g_gpu, self.g_vram, self.g_temp, self.g_pow):
            grow.addWidget(g, 1)
        lay.addLayout(grow, 2)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Процесс", "PID", "VRAM", "Статус"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(self.table, 3)

        row = QHBoxLayout()
        self.term_btn = QPushButton("✖ Terminate выбранный")
        self.term_btn.setObjectName("drop")
        self.term_btn.clicked.connect(self.terminate_sel)
        row.addWidget(self.term_btn)
        row.addStretch(1)
        self.src = QLabel("")
        self.src.setObjectName("muted")
        row.addWidget(self.src)
        lay.addLayout(row)

        # engines() probes 4 ports and nvidia-smi (up to 8 s when the engine
        # is stuck) - poll it in a daemon thread, paint from the cache.
        import threading
        self._eng_lock = threading.Lock()
        self._eng_stop = threading.Event()
        self._eng_cache = None
        self._eng_thread = threading.Thread(target=self._poll_engines, daemon=True,
                                            name="gpu-dashboard")
        self._eng_thread.start()
        self.t = QTimer(self)
        self.t.timeout.connect(self.refresh)
        self.t.start(1000)
        self.refresh()

    def closeEvent(self, ev):
        self._eng_stop.set()
        self.t.stop()
        super().closeEvent(ev)

    def _poll_engines(self):
        while not self._eng_stop.is_set():
            try:
                d = self.app.client.engines()
            except Exception:
                d = None
            with self._eng_lock:
                self._eng_cache = d
            self._eng_stop.wait(2.0)

    def refresh(self):
        with self._eng_lock:
            d = self._eng_cache
        if d is None:
            self.src.setText("Бэкенд не отвечает")
            return
        gpu = d.get("gpu")
        if gpu:
            self.g_gpu.set_value(gpu.get("util"))
            self.g_vram.set_value(gpu["used_mi"] * 100.0 / gpu["total_mi"] if gpu.get("total_mi") else None,
                                  f"{gpu['used_mi'] / 1024:.1f}/{gpu['total_mi'] / 1024:.0f}G")
            self.g_temp.set_value(gpu.get("temp_c") if gpu.get("temp_c", -1) >= 0 else None,
                                  f"{gpu['temp_c']:.0f}" if gpu.get("temp_c", -1) >= 0 else "n/a")
            plim = gpu.get("power_limit_w") or 0
            self.g_pow.set_value(gpu["power_w"] * 100.0 / plim if plim > 0 else None,
                                 f"{gpu['power_w']:.0f}" if gpu.get("power_w", -1) >= 0 else "n/a")
        else:
            for g in (self.g_gpu, self.g_vram, self.g_temp, self.g_pow):
                g.set_value(None)

        rows = list()
        for e in d.get("engines") or []:
            rows.append(("engine", e["name"], e.get("pid") or "—", "",
                         "🟢 healthy" if e.get("healthy") else "🔴 нет ответа"))
        for pr in d.get("gpu_procs") or []:
            rows.append(("gpu", pr["name"], pr["pid"], f"{pr['mem_mi']:.0f} MiB", "на GPU"))
        self.table.setRowCount(len(rows))
        for r, (kind, name, pid, mem, st) in enumerate(rows):
            for ccol, val in enumerate((name, str(pid), mem, st)):
                it = QTableWidgetItem(val)
                if ccol == 1 and isinstance(pid, int):
                    it.setData(Qt.UserRole, pid)
                self.table.setItem(r, ccol, it)
        self.src.setText(f"обновлено {time.strftime('%H:%M:%S')}")

    def _sel_pid(self):
        r = self.table.currentRow()
        if r < 0:
            return 0
        it = self.table.item(r, 1)
        d = it.data(Qt.UserRole) if it else None
        return int(d) if d else 0

    def terminate_sel(self):
        pid = self._sel_pid()
        if not pid:
            self.app.msg("GPU", "Выбери строку процесса с PID (движки или GPU-процессы).")
            return
        if not self.app.confirm("GPU", f"Убить процесс {pid}? YuE2 лаунчер оживит сам, ACE придётся запускать заново."):
            return
        try:
            self.app.client.terminate(pid)
            self.app.msg("GPU", f"Процесс {pid} остановлен.")
        except Exception as e:
            self.app.msg("GPU", f"Ошибка: {e}")
        self.refresh()


class EQCurve(QWidget):
    """Frequency-response curve for the 3-band EQ (low shelf / mid peak / high shelf)."""

    F_LO, F_HI = 30.0, 20000.0
    DB_SPAN = 16.0

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(84)
        self._gains = (0.0, 0.0, 0.0)

    def set_gains(self, low_db, mid_db, high_db):
        self._gains = (low_db, mid_db, high_db)
        self.update()

    def paintEvent(self, ev):
        from PySide6.QtGui import QPainterPath

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#101014"))
        p.setPen(QPen(QColor("#26262c"), 1))
        for k in range(1, 4):
            y = h * k / 4.0
            p.drawLine(0, int(y), w, int(y))
        y0 = int(h / 2)
        p.setPen(QPen(QColor("#3a3a44"), 1))
        p.drawLine(0, y0, w, y0)

        n = 96
        freqs = [self.F_LO * (self.F_HI / self.F_LO) ** (i / (n - 1)) for i in range(n)]
        dbs = gain_curve(freqs, *self._gains)

        def x_of(i):
            return int(i * w / (n - 1))

        def y_of(db):
            return int(h / 2 - db / self.DB_SPAN * (h / 2 - 4))

        path = QPainterPath(QPointF(x_of(0), y_of(dbs[0])))
        for i in range(1, n):
            path.lineTo(x_of(i), y_of(dbs[i]))
        fill = QPainterPath(path)
        fill.lineTo(w, h)
        fill.lineTo(0, h)
        p.setPen(Qt.NoPen)
        p.fillPath(fill, QColor(249, 115, 22, 46))
        p.setPen(QPen(QColor(ACCENT), 2))
        p.drawPath(path)

        p.setPen(QPen(QColor("#8a8a94"), 1))
        f = QFont(self.font())
        f.setPointSize(7)
        p.setFont(f)
        for label, fr in (("100", 100.0), ("1k", 1000.0), ("10k", 10000.0)):
            i = round((math.log10(fr) - math.log10(self.F_LO)) /
                      (math.log10(self.F_HI) - math.log10(self.F_LO)) * (n - 1))
            p.drawText(min(max(x_of(i) - 8, 0), w - 20), h - 2, label)

        lo, mi, hi = self._gains
        p.setPen(QPen(QColor("#c8c8d0"), 1))
        p.drawText(4, 11, f"L{lo:+.0f}  M{mi:+.0f}  H{hi:+.0f} dB")
        p.end()
