"""The metronome's Trainer settings (owner, 25 Nov 2026: "the metronome should have its own training option ... you can
get all the options from songtronome"): Songtronome's Trainer sheet, with its graph of tempo over time."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget)

from src.features import tempo_trainer


class TrainerGraph(QWidget):
    """Tempo over time: the plan's steps (or its straight climb) up to the target line."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.plan, self.config = None, None
        self.setMinimumSize(420, 170)

    def show_plan(self, config, plan):
        self.config, self.plan = config, plan
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#eff1f5"))
        plan = self.plan
        if not plan or not plan["steps"]:
            return
        left, right, top, bottom = 40, self.width() - 12, 12, self.height() - 26
        most = max(plan["total"], plan["T"], 1.0) * 1.02
        lo = int(min(plan["start"], plan["target"]) * 0.92)
        hi = int(max(plan["start"], plan["target"]) * 1.04) + 1
        x = lambda t: left + (right - left) * t / most
        y = lambda b: top + (bottom - top) * (1 - (b - lo) / max(1, hi - lo))
        p.setPen(QColor("#9ca0b0"))
        for b in (lo, (lo + hi) // 2, hi):
            p.drawLine(QPointF(left, y(b)), QPointF(right, y(b)))
            p.drawText(QRectF(0, y(b) - 8, left - 6, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(b))
        minutes = most / 60
        step = 0.5 if minutes <= 2 else 1 if minutes <= 6 else 2 if minutes <= 15 else 5 if minutes <= 40 else 10
        m = 0.0
        while m <= minutes + 1e-9:
            p.drawText(QRectF(x(m * 60) - 20, bottom + 4, 40, 16), Qt.AlignmentFlag.AlignCenter, f"{m:g}")
            m += step
        p.drawText(QRectF(right - 40, bottom + 4, 40, 16), Qt.AlignmentFlag.AlignRight, "min")
        p.setPen(QPen(QColor("#40a02b"), 1, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(left, y(plan["target"])), QPointF(right, y(plan["target"])))
        if plan["line"]:
            path = QPainterPath(QPointF(x(plan["line"][0][0]), y(plan["line"][0][1])))
            for t, b in plan["line"][1:]:
                path.lineTo(x(t), y(b))
            p.setPen(QPen(QColor("#7287fd"), 2))
            p.drawPath(path)
        if self.config["mode"] != "frog":  # the tempo heard: flat for each repeat, stepping up between them
            steps = plan["steps"]
            path = QPainterPath()
            for i, (t, b) in enumerate(steps):
                after = steps[i + 1][0] if i + 1 < len(steps) else plan["total"] + (0 if len(steps) > 1 else 1)
                if i:
                    path.lineTo(x(t), y(b))
                else:
                    path.moveTo(x(t), y(b))
                path.lineTo(x(after), y(b))
            p.setPen(QPen(QColor("#1e66f5"), 2))
            p.drawPath(path)


class TrainerSettings(QDialog):
    """Songtronome's Trainer settings, for the metronome. Changes go straight into ``window.state["trainer"]``."""

    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("Trainer · Metronome")
        self.window_ = window
        c = window.state["trainer"]
        layout = QVBoxLayout(self)
        modes = QHBoxLayout()
        self.modes = QButtonGroup(self)
        for index, (_value, label) in enumerate(tempo_trainer.MODES):
            chip = QPushButton(label)
            chip.setCheckable(True)
            self.modes.addButton(chip, index)
            modes.addWidget(chip)
        modes.addStretch()
        self.modes.idClicked.connect(self._changed)
        layout.addLayout(modes)
        self.what = QLabel()
        self.what.setWordWrap(True)
        self.what.setStyleSheet("color: #6c6f85;")
        layout.addWidget(self.what)
        self.form = QFormLayout()
        self.rows = {}

        def pair(box, choice=None, unit=None):
            holder = QWidget()
            row = QHBoxLayout(holder)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(box)
            if choice is not None:
                row.addWidget(choice)
            if unit:
                row.addWidget(QLabel(unit))
            row.addStretch()
            return holder

        def spin(low, high, decimals=0):
            box = QDoubleSpinBox() if decimals else QSpinBox()
            if decimals:
                box.setDecimals(decimals)
            box.setRange(low, high)
            box.valueChanged.connect(self._changed)
            return box

        def combo(choices):
            box = QComboBox()
            for value, label in choices:
                box.addItem(label, value)
            box.currentIndexChanged.connect(self._changed)
            return box

        self.start, self.start_by = spin(1, 400, 2), combo((("pct", "% of target"), ("bpm", "BPM")))
        self.target = spin(5, 400, 2)
        self.reps = spin(1, 50)
        self.inc, self.inc_by = spin(0.5, 100, 2), combo((("pct", "%"), ("bpm", "BPM")))
        self.curve = combo(tempo_trainer.CURVES)
        self.minutes = spin(1, 120)
        self.frog_n, self.frog_by = spin(1, 200), combo((("min", "minutes"), ("reps", "repeats")))
        self.bars = spin(1, 64)
        self.mark = combo(tempo_trainer.MARKS)
        self.at_end = combo(tempo_trainer.AT_END)
        for key, label, widget in (("start", "Start at", pair(self.start, self.start_by)),
                                   ("target", "Target", pair(self.target, unit="BPM")),
                                   ("reps", "Play each tempo", pair(self.reps, unit="times")),
                                   ("inc", "Then speed up by", pair(self.inc, self.inc_by)),
                                   ("curve", "Curve", self.curve),
                                   ("minutes", "Reach the target in", pair(self.minutes, unit="minutes")),
                                   ("frog", "Reach the target over", pair(self.frog_n, self.frog_by)),
                                   ("bars", "One repeat is", pair(self.bars, unit="bars")),
                                   ("mark", "Mark each new tempo", self.mark),
                                   ("at_end", "At the target", self.at_end)):
            self.form.addRow(label, widget)
            self.rows[key] = widget
        layout.addLayout(self.form)
        self.graph = TrainerGraph()
        layout.addWidget(self.graph)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        buttons = QHBoxLayout()
        go = QPushButton("Start training")
        go.clicked.connect(self._go)
        done = QPushButton("Done")
        done.setDefault(True)
        done.clicked.connect(self.accept)
        off = QPushButton("Turn the trainer off")
        off.clicked.connect(self._off)
        buttons.addWidget(go)
        buttons.addStretch()
        buttons.addWidget(done)
        buttons.addWidget(off)
        layout.addLayout(buttons)

        self._loading = True
        self.modes.button([m for m, _l in tempo_trainer.MODES].index(c["mode"])).setChecked(True)
        self.start.setValue(c["start"])
        self.start_by.setCurrentIndex(self.start_by.findData(c["start_by"]))
        self.target.setValue(c["target"] or window.state["bpm"])
        self.reps.setValue(c["reps"])
        self.inc.setValue(c["inc"])
        self.inc_by.setCurrentIndex(self.inc_by.findData(c["inc_by"]))
        self.curve.setCurrentIndex(self.curve.findData(c["curve"]))
        self.minutes.setValue(int(c["minutes"]))
        self.frog_by.setCurrentIndex(self.frog_by.findData(c["frog_by"]))
        self.frog_n.setValue(int(c["frog_min"] if c["frog_by"] == "min" else c["frog_reps"]))
        self.bars.setValue(c["bars"])
        self.mark.setCurrentIndex(self.mark.findData(c["mark"]))
        self.at_end.setCurrentIndex(self.at_end.findData(c["at_end"]))
        self._frog_by, self._start_by = c["frog_by"], c["start_by"]
        self._loading = False
        self._paint()

    def _changed(self, *_args):
        if self._loading:
            return
        c = self.window_.state["trainer"]
        c["mode"] = tempo_trainer.MODES[self.modes.checkedId()][0]
        self._loading = True
        if self.start_by.currentData() != self._start_by:  # the same start tempo, in the other unit
            target, start = tempo_trainer.targets(c, self.window_.state["bpm"])
            self._start_by = self.start_by.currentData()
            self.start.setValue(round(start / target * 100) if self._start_by == "pct" else round(start))
        if self.frog_by.currentData() != self._frog_by:
            self._frog_by = self.frog_by.currentData()
            self.frog_n.setValue(int(c["frog_min"] if self._frog_by == "min" else c["frog_reps"]))
        self._loading = False
        c.update({"start": self.start.value(), "start_by": self._start_by, "target": self.target.value(),
                  "reps": self.reps.value(), "inc": self.inc.value(), "inc_by": self.inc_by.currentData(),
                  "curve": self.curve.currentData(), "minutes": self.minutes.value(), "frog_by": self._frog_by,
                  "bars": self.bars.value(), "mark": self.mark.currentData(), "at_end": self.at_end.currentData()})
        c["frog_min" if self._frog_by == "min" else "frog_reps"] = self.frog_n.value()
        c.update(tempo_trainer.clean_config(c))
        self._paint()

    def _paint(self):
        c, s = self.window_.state["trainer"], self.window_.state
        mode = c["mode"]
        shown = {"start": True, "target": True, "reps": mode == "steps" or (mode == "taper" and c["curve"] in tempo_trainer.EQ),
                 "inc": mode == "steps", "curve": mode == "taper", "minutes": tempo_trainer.timed(c), "frog": mode == "frog",
                 "bars": True, "mark": mode != "frog", "at_end": True}
        for key, widget in self.rows.items():
            widget.setVisible(shown[key])
            label = self.form.labelForField(widget)
            if label is not None:
                label.setVisible(shown[key])
        self.what.setText(tempo_trainer.explain(c))
        plan = tempo_trainer.plan(c, s["bpm"], s["n"], s["d"])
        self.graph.show_plan(c, plan)
        self.summary.setText(tempo_trainer.summary(c, plan))

    def _go(self):
        """Start training now, from the start of the plan."""
        self.accept()
        window = self.window_
        window.state["trainer"]["on"] = True
        window.trainer_box.blockSignals(True)
        window.trainer_box.setChecked(True)
        window.trainer_box.blockSignals(False)
        window.stop()
        window.start()

    def _off(self):
        self.window_.state["trainer"]["on"] = False
        self.window_.trainer_box.blockSignals(True)
        self.window_.trainer_box.setChecked(False)
        self.window_.trainer_box.blockSignals(False)
        self.reject()
