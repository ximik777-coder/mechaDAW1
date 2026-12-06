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

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QSlider, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

ACCENT = "#f97316"
VIOLET = "#8b5cf6"
CLIP_COLORS = ["#f97316", "#8b5cf6", "#22c55e", "#38bdf8", "#eab308", "#ec4899"]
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
        p.fillRect(self.rect(), QColor("#101013"))
        if not self.tl or not self.tl.get("chunks"):
            p.setPen(QColor("#71717a"))
            p.drawText(self.rect(), Qt.AlignCenter, "Выбери трек — таймлайн появится здесь")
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
            clip = QRectF(x0 + 1, RULER_H + 3, x1 - x0 - 2, h - 14 - RULER_H - 6)
            col = QColor(CLIP_COLORS[k % len(CLIP_COLORS)])
            col.setAlpha(46)
            p.setPen(QPen(QColor(CLIP_COLORS[k % len(CLIP_COLORS)]), 1))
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
                p.setBrush(QColor(CLIP_COLORS[k % len(CLIP_COLORS)]))
                p.setPen(Qt.NoPen)
                p.drawPolygon(poly)

            p.setPen(QColor("#fafafa"))
            p.setFont(QFont("Segoe UI", 7, QFont.Bold))
            p.drawText(QRectF(clip.left() + 4, clip.top() + 2, clip.width() - 6, 12),
                       Qt.AlignLeft | Qt.AlignTop, c.get("tag", f"Кусок {c.get('chunk')}"))

        cx = x(min(self.pos_s, dur))
        p.setPen(QPen(QColor("#ef4444"), 2))
        p.drawLine(int(cx), RULER_H, int(cx), h - 14)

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
        self.resize(760, 560)
        lay = QVBoxLayout(self)
        grow = QHBoxLayout()
        self.g_gpu = Gauge("GPU", "%")
        self.g_vram = Gauge("VRAM", "%")
        self.g_temp = Gauge("Temp", "°C")
        self.g_pow = Gauge("Power", "W")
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

        self.t = QTimer(self)
        self.t.timeout.connect(self.refresh)
        self.t.start(2000)
        self.refresh()

    def refresh(self):
        try:
            d = self.app.client.engines()
        except Exception:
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
