"""MechaDAW Pro widgets (Stage 29, v2.2).

Custom QPainter controls for the "Ночной горизонт v2.2" skin plus the
"Движки и Модели" manager / first-run setup wizard. Every control is bound
to a real backend endpoint through desktop/bridge.py - no decorative fakes:

  ToggleSwitch       - animated on/off pill (replaces plain QCheckBox look)
  SpectrumAnalyzer   - log-frequency analyzer over /api/tracks/{id}/spectrum
  RotaryKnob         - drag/wheel knob, emits valueChanged(int) like QSlider
  ModelsManagerDialog- per-component status, Скачать/Докачать/Обновить, live
                       progress + speed + log via /api/models/*
  ModelsManagerDialog(wizard=True) - first-run download of required parts

Pure helpers (fmt_bytes, spectrum_points, knob_angle) are Qt-free so they
are unit-testable headless.
"""

import math

from theme import ACCENT, DANGER, EMERALD, EMERALD_HI, FIELD, LINE, MUTED, ORANGE_HI, PANEL, TEXT, WARN


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def fmt_bytes(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"


def spectrum_points(bands, width, height, floor_db=-60.0):
    """Map 0..1 log-spaced band magnitudes to (x, y) poly points.

    Magnitudes are converted to dB so quiet highs stay visible (a linear
    plot flattens everything above 4 kHz to the floor)."""
    n = len(bands or [])
    if n < 2 or width <= 0 or height <= 0:
        return []
    pts = []
    for i, v in enumerate(bands):
        db = 20.0 * math.log10(max(float(v), 1e-6))
        norm = min(1.0, max(0.0, (db - floor_db) / -floor_db))
        pts.append((i * (width - 1) / (n - 1), (height - 1) * (1.0 - norm)))
    return pts


def knob_angle(value, lo, hi, sweep=270.0):
    """Indicator angle in degrees (Qt convention, 0 = 3 o'clock, CCW+)."""
    span = (hi - lo) or 1
    t = (min(hi, max(lo, value)) - lo) / span
    return 225.0 - t * sweep


FREQ_LABELS = ((20, "20"), (100, "100"), (1000, "1k"), (5000, "5k"), (20000, "20k"))


def freq_x(hz, width, lo=20.0, hi=20000.0):
    return (math.log10(hz) - math.log10(lo)) / (math.log10(hi) - math.log10(lo)) * (width - 1)


try:
    from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal, Property, QPropertyAnimation
    from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
    from PySide6.QtWidgets import (QAbstractButton, QDialog, QFrame, QGridLayout, QHBoxLayout,
                                   QLabel, QPlainTextEdit, QProgressBar, QPushButton,
                                   QVBoxLayout, QWidget)
    HAVE_QT = True
except Exception:  # headless test env without PySide6
    HAVE_QT = False


if HAVE_QT:

    class ToggleSwitch(QAbstractButton):
        """Animated pill toggle; drop-in for QCheckBox (checked / toggled)."""

        def __init__(self, text="", parent=None):
            super().__init__(parent)
            self.setCheckable(True)
            self.setText(text)
            self.setCursor(Qt.PointingHandCursor)
            self._pos = 0.0
            self._anim = QPropertyAnimation(self, b"knob", self)
            self._anim.setDuration(140)
            self.toggled.connect(self._animate)

        def _get_knob(self):
            return self._pos

        def _set_knob(self, v):
            self._pos = v
            self.update()

        knob = Property(float, _get_knob, _set_knob)

        def _animate(self, on):
            self._anim.stop()
            self._anim.setStartValue(self._pos)
            self._anim.setEndValue(1.0 if on else 0.0)
            self._anim.start()

        def setChecked(self, on):  # noqa: N802 - Qt API
            super().setChecked(on)
            self._pos = 1.0 if on else 0.0
            self.update()

        def sizeHint(self):  # noqa: N802
            from PySide6.QtCore import QSize
            w = 40 + (self.fontMetrics().horizontalAdvance(self.text()) + 10 if self.text() else 0)
            return QSize(w, 22)

        def paintEvent(self, _ev):  # noqa: N802
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            track = QRectF(1, 3, 36, 16)
            on_col = QColor(EMERALD)
            off_col = QColor(LINE)
            c = QColor(
                int(off_col.red() + (on_col.red() - off_col.red()) * self._pos),
                int(off_col.green() + (on_col.green() - off_col.green()) * self._pos),
                int(off_col.blue() + (on_col.blue() - off_col.blue()) * self._pos))
            if not self.isEnabled():
                c.setAlpha(90)
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(track, 8, 8)
            p.setBrush(QColor(TEXT))
            x = 3 + self._pos * 20
            p.drawEllipse(QRectF(x, 5, 12, 12))
            if self.text():
                p.setPen(QColor(TEXT if self.isEnabled() else MUTED))
                p.drawText(QRectF(44, 0, self.width() - 44, self.height()),
                           Qt.AlignVCenter | Qt.AlignLeft, self.text())
            p.end()

    class SpectrumAnalyzer(QWidget):
        """Log-frequency analyzer: gold filled curve, dB grid, Hz labels."""

        def __init__(self, parent=None):
            super().__init__(parent)
            self.bands = []
            self.setMinimumHeight(150)
            self._status = "Выберите трек - спектр финального WAV"

        def set_bands(self, bands):
            self.bands = [float(b) for b in (bands or [])]
            self._status = "" if self.bands else "Нет спектра (WAV не найден)"
            self.update()

        def paintEvent(self, _ev):  # noqa: N802
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            w, h = self.width(), self.height()
            p.fillRect(self.rect(), QColor(FIELD))
            grid = QPen(QColor(LINE))
            grid.setWidth(1)
            p.setPen(grid)
            plot_h = h - 16
            for db in (-12, -24, -36, -48):
                y = plot_h * (db / -60.0)
                p.drawLine(0, int(y), w, int(y))
            p.setPen(QColor(MUTED))
            for hz, lab in FREQ_LABELS:
                x = freq_x(hz, w)
                p.setPen(grid)
                p.drawLine(int(x), 0, int(x), plot_h)
                p.setPen(QColor(MUTED))
                p.drawText(QRectF(min(max(x - 15, 0), w - 30), plot_h + 1, 30, 14),
                           Qt.AlignCenter, lab)
            pts = spectrum_points(self.bands, w, plot_h)
            if pts:
                path = QPainterPath(QPointF(0, plot_h))
                for x, y in pts:
                    path.lineTo(x, y)
                path.lineTo(w - 1, plot_h)
                path.closeSubpath()
                g = QLinearGradient(0, 0, 0, plot_h)
                top = QColor(ACCENT)
                top.setAlpha(150)
                bot = QColor(ACCENT)
                bot.setAlpha(10)
                g.setColorAt(0, top)
                g.setColorAt(1, bot)
                p.fillPath(path, g)
                pen = QPen(QColor(ORANGE_HI))
                pen.setWidthF(1.6)
                p.setPen(pen)
                line = QPainterPath(QPointF(*pts[0]))
                for x, y in pts[1:]:
                    line.lineTo(x, y)
                p.drawPath(line)
            elif self._status:
                p.setPen(QColor(MUTED))
                p.drawText(self.rect(), Qt.AlignCenter, self._status)
            p.end()

    class RotaryKnob(QWidget):
        """Rotary knob with QSlider-compatible value()/setValue()/valueChanged."""

        valueChanged = Signal(int)

        def __init__(self, label, lo=-120, hi=120, value=0, fmt=None, parent=None):
            super().__init__(parent)
            self.label, self.lo, self.hi = label, lo, hi
            self._v = value
            self.fmt = fmt or (lambda v: f"{v / 10:+.1f} dB")
            self._drag_y = None
            self.setFixedSize(76, 92)
            self.setCursor(Qt.SizeVerCursor)
            self.setToolTip(f"{label}: тяните вверх/вниз или колесо; двойной клик = 0")

        def value(self):
            return self._v

        def setValue(self, v):  # noqa: N802
            v = int(min(self.hi, max(self.lo, v)))
            if v != self._v:
                self._v = v
                self.valueChanged.emit(v)
                self.update()

        def mousePressEvent(self, ev):  # noqa: N802
            self._drag_y = ev.position().y()

        def mouseMoveEvent(self, ev):  # noqa: N802
            if self._drag_y is None:
                return
            dy = self._drag_y - ev.position().y()
            step = (self.hi - self.lo) / 150.0
            if abs(dy * step) >= 1:
                self.setValue(self._v + int(dy * step))
                self._drag_y = ev.position().y()

        def mouseReleaseEvent(self, _ev):  # noqa: N802
            self._drag_y = None

        def mouseDoubleClickEvent(self, _ev):  # noqa: N802
            self.setValue(0 if self.lo <= 0 <= self.hi else self.lo)

        def wheelEvent(self, ev):  # noqa: N802
            self.setValue(self._v + (5 if ev.angleDelta().y() > 0 else -5))

        def paintEvent(self, _ev):  # noqa: N802
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            r = QRectF(14, 6, 48, 48)
            p.setPen(QPen(QColor(LINE), 4, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(r, int(225 * 16), int(-270 * 16))
            zero = knob_angle(0 if self.lo <= 0 <= self.hi else self.lo, self.lo, self.hi)
            cur = knob_angle(self._v, self.lo, self.hi)
            p.setPen(QPen(QColor(ACCENT), 4, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(r, int(zero * 16), int((cur - zero) * 16))
            g = QLinearGradient(0, 12, 0, 48)
            g.setColorAt(0, QColor("#2a303b"))
            g.setColorAt(1, QColor(PANEL))
            p.setPen(QPen(QColor(LINE), 1))
            p.setBrush(g)
            p.drawEllipse(QRectF(21, 13, 34, 34))
            a = math.radians(cur)
            cx, cy = 38, 30
            p.setPen(QPen(QColor(ORANGE_HI), 2.4, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(cx + 6 * math.cos(a), cy - 6 * math.sin(a)),
                       QPointF(cx + 14 * math.cos(a), cy - 14 * math.sin(a)))
            p.setPen(QColor(TEXT))
            p.drawText(QRectF(0, 56, 76, 16), Qt.AlignCenter, self.fmt(self._v))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(0, 72, 76, 16), Qt.AlignCenter, self.label)
            p.end()

    # -----------------------------------------------------------------------
    # Engines & Models Manager
    # -----------------------------------------------------------------------

    def _pill(text, kind="pill"):
        lab = QLabel(text)
        lab.setObjectName(kind)
        return lab

    class _ComponentCard(QFrame):
        def __init__(self, dlg, comp):
            super().__init__()
            self.setObjectName("card")
            self.dlg, self.name = dlg, comp["name"]
            lay = QGridLayout(self)
            lay.setContentsMargins(12, 10, 12, 10)
            self.title = QLabel(comp["label"])
            self.title.setObjectName("head")
            self.state = _pill("")
            self.port = _pill("")
            self.info = QLabel("")
            self.info.setObjectName("muted")
            self.dl = QPushButton("Скачать / Докачать")
            self.dl.setObjectName("primary")
            self.dl.clicked.connect(lambda: dlg.start(self.name, False))
            self.up = QPushButton("Обновить с HuggingFace")
            self.up.setObjectName("ghost")
            self.up.setToolTip("Перекачать заново и пересчитать sha256 в models_manifest.json")
            self.up.clicked.connect(lambda: dlg.start(self.name, True))
            lay.addWidget(self.title, 0, 0)
            lay.addWidget(self.state, 0, 1, Qt.AlignRight)
            lay.addWidget(self.port, 0, 2, Qt.AlignRight)
            lay.addWidget(self.info, 1, 0, 1, 3)
            btns = QHBoxLayout()
            btns.addWidget(self.dl)
            btns.addWidget(self.up)
            btns.addStretch(1)
            lay.addLayout(btns, 2, 0, 1, 3)
            self.update_from(comp)

        def update_from(self, c):
            if c["verified"]:
                txt, kind = "Готово • sha256 OK", "pillOk"
            elif c["installed"]:
                txt, kind = "Установлено • без sha256", "pillWarn"
            elif c["present"]:
                txt, kind = f"Частично {c['present']}/{c['total']}", "pillWarn"
            else:
                txt, kind = "Не скачано" + (" (обязательно)" if c["required"] else ""), "pillBad"
            self.state.setText(txt)
            self.state.setObjectName(kind)
            self.state.style().unpolish(self.state)
            self.state.style().polish(self.state)
            online = c.get("port_online")
            self.port.setText(f":{c['port']} {'online' if online else 'offline'}")
            self.port.setObjectName("pillOk" if online else "pill")
            self.port.style().unpolish(self.port)
            self.port.style().polish(self.port)
            extra = "" if c.get("extracted", True) else " • архив не распакован"
            self.info.setText(f"{c['present']}/{c['total']} файлов • {fmt_bytes(c['bytes'])} на диске{extra}")
            self.dl.setText("Докачать" if c["present"] and not c["installed"] else "Скачать / Докачать")

    class ModelsManagerDialog(QDialog):
        """Движки и Модели: status, download/resume/refresh, live progress."""

        def __init__(self, app, wizard=False):
            super().__init__(app)
            self.app = app
            self.client = app.client
            self.wizard = wizard
            self.cards = {}
            self.setWindowTitle("Мастер первого запуска" if wizard else "Движки и Модели")
            self.resize(640, 640)
            lay = QVBoxLayout(self)
            head = QLabel("Мастер первого запуска - не хватает обязательных моделей"
                          if wizard else "Движки и Модели")
            head.setObjectName("brand")
            lay.addWidget(head)
            sub = QLabel("Файлы качаются с HuggingFace в папки models/, engine_win/, acestep/. "
                         "Прерванная загрузка продолжается с места (.part + HTTP Range); "
                         "целостность фиксируется в models_manifest.json (sha256).")
            sub.setObjectName("muted")
            sub.setWordWrap(True)
            lay.addWidget(sub)
            self.cards_box = QVBoxLayout()
            lay.addLayout(self.cards_box)
            prog = QFrame()
            prog.setObjectName("card")
            pl = QVBoxLayout(prog)
            self.cur = QLabel("Загрузка не идёт")
            self.cur.setObjectName("cardTitle")
            self.bar = QProgressBar()
            self.bar.setRange(0, 1000)
            self.bar.setFixedHeight(16)
            self.speed = QLabel("")
            self.speed.setObjectName("muted")
            self.log = QPlainTextEdit()
            self.log.setReadOnly(True)
            self.log.setFixedHeight(120)
            pl.addWidget(self.cur)
            pl.addWidget(self.bar)
            pl.addWidget(self.speed)
            pl.addWidget(self.log)
            lay.addWidget(prog)
            row = QHBoxLayout()
            if wizard:
                self.all_btn = QPushButton("Скачать обязательные компоненты")
                self.all_btn.clicked.connect(lambda: self.start("required", False))
            else:
                self.all_btn = QPushButton("Скачать всё")
                self.all_btn.clicked.connect(lambda: self.start("all", False))
            self.all_btn.setObjectName("primary")
            self.cancel_btn = QPushButton("Отмена загрузки")
            self.cancel_btn.setObjectName("drop")
            self.cancel_btn.clicked.connect(self.cancel)
            close = QPushButton("Позже" if wizard else "Закрыть")
            close.setObjectName("ghost")
            close.clicked.connect(self.reject)
            row.addWidget(self.all_btn)
            row.addWidget(self.cancel_btn)
            row.addStretch(1)
            row.addWidget(close)
            lay.addLayout(row)
            self._log_len = 0
            self._timer = QTimer(self)
            self._timer.timeout.connect(self.poll)
            self._timer.start(700)
            self.reload()

        def reload(self):
            self.app.run_bg(self.client.models_status, self._apply, on_error=self._err)

        def _err(self, e):
            self.cur.setText(f"Бэкенд недоступен: {e}")

        def _apply(self, d):
            comps = d.get("components", [])
            if self.wizard:
                comps = [c for c in comps if c["required"]]
            for c in comps:
                card = self.cards.get(c["name"])
                if card is None:
                    card = _ComponentCard(self, c)
                    self.cards[c["name"]] = card
                    self.cards_box.addWidget(card)
                else:
                    card.update_from(c)
            self._apply_progress(d.get("download") or {})
            if self.wizard and not d.get("missing_required"):
                self.cur.setText("Все обязательные компоненты на месте - можно генерировать")
                self.all_btn.setEnabled(False)

        def start(self, component, force):
            def _done(_r):
                self.log.clear()
                self._log_len = 0
                self.poll()
            self.app.run_bg(lambda: self.client.models_download(component, force), _done,
                            on_error=lambda e: self.app.msg("Загрузка", str(e)))

        def cancel(self):
            self.app.run_bg(self.client.models_cancel)

        def poll(self):
            if not self.isVisible():
                return
            self.app.run_bg(self.client.models_progress, self._apply_progress, on_error=lambda _e: None)

        def _apply_progress(self, st):
            running = bool(st.get("running"))
            for card in self.cards.values():
                card.dl.setEnabled(not running)
                card.up.setEnabled(not running)
            self.all_btn.setEnabled(not running)
            self.cancel_btn.setEnabled(running)
            if running:
                comp = st.get("component") or ""
                label = self.cards[comp].title.text() if comp in self.cards else comp
                self.cur.setText(f"{label}: файл {st.get('file_idx', 0)}/{st.get('files', 0)}")
                self.bar.setValue(int(st.get("pct", 0) * 10))
                self.speed.setText(f"{fmt_bytes(st.get('done'))} / {fmt_bytes(st.get('total'))} "
                                   f"• {st.get('speed_mbps', 0):.1f} MB/s")
            elif st.get("finished"):
                err = st.get("error")
                self.cur.setText("Отменено - нажмите Докачать, чтобы продолжить" if err == "cancelled"
                                 else f"Ошибка: {err}" if err else "Загрузка завершена")
                if not err:
                    self.bar.setValue(1000)
            lines = st.get("log") or []
            if len(lines) != self._log_len:
                self.log.setPlainText("\n".join(lines))
                self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
                if self._log_len and not running:
                    self.reload()
                self._log_len = len(lines)
