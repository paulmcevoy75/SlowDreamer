from PySide6.QtCore import Qt, QLineF, QPoint, QRect, QSize, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QLayout, QMainWindow, QProxyStyle, QSlider, QSplitter, QSplitterHandle, QStyle, QStyleOptionSlider,
    QWidget,
)

GRIP_SIZE = 12  # the height of every draggable edge, in the window's own pixels


class FlowLayout(QLayout):
    """A row that wraps (owner, 16 Nov: "make everything fit cleanly on any size screen"): items go left to right
    and move down to a new row when the width runs out. In a row, the extra space goes into the gaps before items
    added with spread=True, so a wide window looks as before (play controls at the left, zoom in the middle, time at
    the right), and a narrow one stacks the same groups in two or three rows instead of running off the screen."""

    def __init__(self, parent=None, spacing=6, row_spacing=4):
        super().__init__(parent)
        self._items, self._spread = [], []
        self._spacing, self._row_spacing = spacing, row_spacing

    def addItem(self, item):
        self._items.append(item)
        self._spread.append(False)

    def addWidget(self, widget, spread=False):
        super().addWidget(widget)
        self._spread[-1] = spread

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        if 0 <= index < len(self._items):
            self._spread.pop(index)
            return self._items.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        height = self._arrange(rect, apply=True)
        # Windows and docks don't ask a layout how tall it must be at a given width, so the widget this row fills
        # is told directly: otherwise a wrapped second or third row was hidden under the panel below.
        holder = self.parentWidget()
        if holder is not None and holder.layout() is self and holder.minimumHeight() != height:
            holder.setMinimumHeight(height)

    def _shown(self):
        return [(item, spread) for item, spread in zip(self._items, self._spread) if not item.isEmpty()]

    def sizeHint(self):
        m = self.contentsMargins()
        shown = self._shown()
        width = sum(item.sizeHint().width() for item, _ in shown) + self._spacing * max(0, len(shown) - 1)
        height = max((item.sizeHint().height() for item, _ in shown), default=0)
        return QSize(width + m.left() + m.right(), height + m.top() + m.bottom())

    def minimumSize(self):
        m = self.contentsMargins()
        shown = self._shown()
        width = max((item.minimumSize().width() for item, _ in shown), default=0)
        height = max((item.minimumSize().height() for item, _ in shown), default=0)
        return QSize(width + m.left() + m.right(), height + m.top() + m.bottom())

    def rows(self, width):
        """The items in each row for a given width (for tests and _arrange)."""
        m = self.contentsMargins()
        room = width - m.left() - m.right()
        rows, row, used = [], [], 0
        for item, spread in self._shown():
            w = item.sizeHint().width()
            if row and used + self._spacing + w > room:
                rows.append(row)
                row, used = [], 0
            used += (self._spacing if row else 0) + w
            row.append((item, spread))
        if row:
            rows.append(row)
        return rows

    def _arrange(self, rect, apply):
        m = self.contentsMargins()
        x0, y = rect.x() + m.left(), rect.y() + m.top()
        room = rect.width() - m.left() - m.right()
        rows = self.rows(rect.width())
        for number, row in enumerate(rows):
            height = max(item.sizeHint().height() for item, _ in row)
            used = sum(item.sizeHint().width() for item, _ in row) + self._spacing * (len(row) - 1)
            gaps = [i for i, (_, spread) in enumerate(row) if spread and i > 0]
            extra = max(0, room - used)
            x = x0
            for i, (item, _) in enumerate(row):
                if i in gaps:
                    x += extra // len(gaps)
                size = item.sizeHint()
                if apply:
                    item.setGeometry(QRect(QPoint(x, y + (height - size.height()) // 2), size))
                x += size.width() + self._spacing
            y += height + (self._row_spacing if number < len(rows) - 1 else 0)
        return y - rect.y() + m.bottom()


class ElideLabel(QLabel):
    """A one-line label that gives up room when the window is narrow, ending its text in "…" instead of pushing the
    window wider than the screen (owner, 16 Nov: the status bar's text was cut off at the right). The whole text is
    in its tooltip when shortened."""

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), 60), hint.height())

    def setText(self, text):
        super().setText(text)
        self.updateGeometry()

    def paintEvent(self, event):
        rect = self.contentsRect()
        shown = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, rect.width())
        self.setToolTip(self.text() if shown != self.text() else "")
        painter = QPainter(self)
        painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        painter.drawText(rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), shown)


def group(*widgets, spacing=6):
    """Widgets kept together on one row of a FlowLayout."""
    holder = QWidget()
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(spacing)
    for widget in widgets:
        if isinstance(widget, int):
            row.addSpacing(widget)
        else:
            row.addWidget(widget)
    return holder


class AppStyle(QProxyStyle):
    """Fusion, with the edge above the bottom panels as tall as the video's divider. Fusion with the app's style
    sheet otherwise makes that edge half height, which squashed its dots (owner, 16 Nov)."""

    def __init__(self):
        super().__init__("Fusion")

    def pixelMetric(self, metric, option=None, widget=None):
        if metric == QStyle.PixelMetric.PM_DockWidgetSeparatorExtent:
            return GRIP_SIZE
        return super().pixelMetric(metric, option, widget)


def format_time(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    minutes = int(seconds // 60)
    return f"{minutes}:{seconds - minutes * 60:04.1f}"


class ResetSlider(QSlider):
    """Clicking the handle (without dragging) jumps to ``reset_value``.

    Clicking the groove jumps straight to that point instead of paging, and an
    optional ``snap`` rounds dragged values (e.g. to 5% steps).
    """

    def __init__(self, orientation, reset_value=0, snap=1, parent=None):
        super().__init__(orientation, parent)
        self.reset_value = reset_value
        self.snap = max(1, snap)
        self._handle_press = None
        self.setSingleStep(self.snap)
        self.setPageStep(self.snap)

    def _handle_rect(self):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        return self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, self
        )

    def _reset_x(self):
        """Where the handle's middle is at ``reset_value``, measured the way the style places the handle (owner,
        3 Dec 2026: at 100% the handle sat a little off the black line). The style's groove can be narrower than
        the slider, so the handle is moved from where it is now by the style's own steps."""
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        handle = self._handle_rect()
        groove = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderGroove, self)
        span = max(1, groove.width() - handle.width())
        here = QStyle.sliderPositionFromValue(self.minimum(), self.maximum(), self.value(), span, False)
        there = QStyle.sliderPositionFromValue(self.minimum(), self.maximum(), self.reset_value, span, False)
        return handle.left() + handle.width() / 2 + (there - here)  # not rounded: drawn exactly on the handle's middle

    MARK_GRAB = 10  # pixels either side of the mark that click back to the normal setting

    def paintEvent(self, event):
        # A mark for the normal setting (owner, 24 Nov 2026: "thicker, taller and black ... a more positive place to
        # click to go back to 100%"); clicking near it goes straight back there.
        super().paintEvent(event)
        if self.minimum() <= self.reset_value <= self.maximum():
            painter = QPainter(self)
            painter.setPen(QPen(QColor("#000000"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            x = self._reset_x()
            painter.drawLine(QLineF(x, 0, x, self.height()))

    def _value_at(self, x):
        handle = self._handle_rect()
        span = max(1, self.width() - handle.width())
        fraction = max(0.0, min(1.0, (x - handle.width() / 2) / span))
        return self.minimum() + fraction * (self.maximum() - self.minimum())

    def snapped(self, value):
        return int(round(value / self.snap) * self.snap)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            point = event.position().toPoint()
            if abs(point.x() - self._reset_x()) <= self.MARK_GRAB and self.minimum() <= self.reset_value <= self.maximum():
                self._handle_press = None
                self.setValue(self.reset_value)
                event.accept()
                return
            if self._handle_rect().contains(point):
                self._handle_press = point
            else:
                self._handle_press = None
                self.setValue(self.snapped(self._value_at(point.x())))
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._handle_press is not None and (event.position().toPoint() - self._handle_press).manhattanLength() > 3:
            self._handle_press = None
        super().mouseMoveEvent(event)
        if self.isSliderDown() and self.snap > 1:
            self.setValue(self.snapped(self.value()))

    def mouseReleaseEvent(self, event):
        clicked_handle = self._handle_press is not None and event.button() == Qt.MouseButton.LeftButton
        self._handle_press = None
        super().mouseReleaseEvent(event)
        if clicked_handle:
            self.setValue(self.reset_value)

    def mouseDoubleClickEvent(self, event):
        # Qt treats a double-click as two jumps; keep it as a single click.
        event.accept()


def _draw_grip(painter, rect, vertical, hover):
    """The grey bar with a pill of four dots that marks every draggable edge."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.fillRect(rect, QColor("#585b70" if hover else "#45475a"))
    center = rect.center()
    pill = QRect(center.x() - 28, center.y() - 4, 56, 8) if vertical else QRect(center.x() - 4, center.y() - 28, 8, 56)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#89b4fa" if hover else "#7f849c"))
    painter.drawRoundedRect(pill, 4, 4)
    painter.setBrush(QColor("#1e1e2e"))
    for delta in (-15, -5, 5, 15):
        x, y = (center.x() + delta, center.y()) if vertical else (center.x(), center.y() + delta)
        painter.drawEllipse(x - 2, y - 2, 4, 4)


# One look for the app's moving parts (owner, 15 Nov: "make things consistent color and form wise"): every scroll
# bar a blue handle on a light grey track, as on the score; every divider the dark grip.
ACCENT = "#1e66f5"
ACCENT_HOVER = "#4c7ff7"
TRACK = "#dce0e8"
GRIP = "#45475a"
GRIP_HOVER = "#585b70"
SCROLLBAR_STYLE = (
    f"QScrollBar:horizontal {{ background: {TRACK}; height: 14px; margin: 0; border: none; }}"
    f"QScrollBar:vertical {{ background: {TRACK}; width: 14px; margin: 0; border: none; }}"
    f"QScrollBar::handle:horizontal {{ background: {ACCENT}; min-width: 30px; border-radius: 5px; margin: 2px; }}"
    f"QScrollBar::handle:vertical {{ background: {ACCENT}; min-height: 30px; border-radius: 5px; margin: 2px; }}"
    f"QScrollBar::handle:hover {{ background: {ACCENT_HOVER}; }}"
    "QScrollBar::handle:disabled { background: #bcc0cc; }"
    "QScrollBar::add-line, QScrollBar::sub-line { width: 0px; height: 0px; border: none; background: none; }"
    "QScrollBar::add-page, QScrollBar::sub-page { background: none; }")
SPLITTER_HANDLE_STYLE = f"QSplitter::handle {{ background: {GRIP}; }} QSplitter::handle:hover {{ background: {GRIP_HOVER}; }}"


def apply_app_style(qt_app):
    """The shared look, for every window and dialog."""
    sheet = qt_app.styleSheet() or ""
    if SCROLLBAR_STYLE not in sheet:
        qt_app.setStyleSheet(sheet + SCROLLBAR_STYLE)


def grip_separator_style():
    """A style sheet giving a window's panel edges (above the notes, drums and mixer) the same grip as the video's."""
    from src.core.system import app_data_dir
    folder = app_data_dir() / "ui"
    paths = {}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for hover in (False, True):
            image = QImage(80, 12, QImage.Format.Format_ARGB32)
            image.fill(QColor("#585b70" if hover else "#45475a"))
            painter = QPainter(image)
            _draw_grip(painter, QRect(0, 0, 80, 12), True, hover)
            painter.end()
            path = folder / f"grip{'-hover' if hover else ''}.png"
            image.save(str(path))
            paths[hover] = path.as_posix()
    except OSError:
        return "QMainWindow::separator { background: #45475a; height: 12px; } QMainWindow::separator:hover { background: #585b70; }"
    return (f"QMainWindow::separator {{ background: #45475a; width: 12px; height: 12px; image: url({paths[False]}); }}"
            f" QMainWindow::separator:hover {{ background: #585b70; image: url({paths[True]}); }}")


class GripHandle(QSplitterHandle):
    def paintEvent(self, event):
        painter = QPainter(self)
        _draw_grip(painter, self.rect(), self.orientation() == Qt.Orientation.Vertical, self.underMouse())

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event):
        """Double-click: the area below (or to the right) goes off the screen; again brings it back (owner, 25 Nov)."""
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mouseDoubleClickEvent(event)
        splitter = self.splitter()
        index = splitter.indexOf(self)
        sizes = splitter.sizes()
        if index <= 0 or index >= len(sizes) or not (splitter.widget(index - 1).isVisible() and splitter.widget(index).isVisible()):
            return  # nothing above to take the room (an audio track has no video)
        total = sizes[index - 1] + sizes[index]
        if sizes[index] > 0:
            self._was = sizes[index]
            splitter.setCollapsible(index, True)
            sizes[index - 1], sizes[index] = total, 0
        else:
            back = min(getattr(self, "_was", 0) or total // 3, total)
            sizes[index - 1], sizes[index] = total - back, back
        splitter.setSizes(sizes)
        event.accept()

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        # Dragged on past an area that is already shut (owner, 19 Nov: the video's divider pulled down with the
        # waveform shut should go on to shut the score): the splitter passes the extra distance on.
        splitter = self.splitter()
        push = getattr(splitter, "push_past", None)
        if push is None or not (event.buttons() & Qt.MouseButton.LeftButton):
            return
        index = splitter.indexOf(self)
        vertical = self.orientation() == Qt.Orientation.Vertical
        pointer = splitter.mapFromGlobal(event.globalPosition().toPoint())
        here = self.geometry()
        if index == splitter.count() - 1 and splitter.sizes()[index] == 0:
            beyond = (pointer.y() - here.bottom()) if vertical else (pointer.x() - here.right())
            if beyond > 0:
                push(beyond)


class GripSplitter(QSplitter):
    """Splitter whose handle shows grip dots, making it obviously draggable."""

    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self.setHandleWidth(12)

    def createHandle(self):
        return GripHandle(self.orientation(), self)


class VideoWindow(QMainWindow):
    closeRequested = Signal()

    def closeEvent(self, event):
        self.closeRequested.emit()
        event.accept()


class MixerSwitch(QWidget):
    """The mixer's on/off switch beside the score (owner, 17 Nov: "a two position slider with a sort of apple/iPod
    blue vertical slider", instead of the arrow bar): a rounded track, blue when the mixer is open, with a white
    knob that slides up (open) or down (closed). Clicking asks for the change; ``set_on`` shows the result."""

    clicked = Signal()
    BLUE, GREY = "#0a84ff", "#c7c7cc"

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtCore import QVariantAnimation
        self.on = False
        self._knob = 1.0  # 0 at the top (open), 1 at the bottom (closed)
        self._move = QVariantAnimation(self)
        self._move.setDuration(160)
        self._move.valueChanged.connect(self._slid)
        self.setFixedWidth(30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Open or close the mixer")

    def _slid(self, value):
        self._knob = float(value)
        self.update()

    def set_on(self, on):
        if on == self.on:
            return
        self.on = on
        self._move.stop()
        self._move.setStartValue(self._knob)
        self._move.setEndValue(0.0 if on else 1.0)
        self._move.start()

    def click(self):
        self.clicked.emit()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def paintEvent(self, _event):
        from PySide6.QtGui import QColor, QFont, QPainter
        from PySide6.QtCore import QRectF
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = 24.0
        height = 46.0
        x = (self.width() - width) / 2
        y = max(4.0, (self.height() - height) / 2)
        blend = 1.0 - self._knob  # 1 when fully open
        grey, blue = QColor(self.GREY), QColor(self.BLUE)
        track = QColor(int(grey.red() + (blue.red() - grey.red()) * blend), int(grey.green() + (blue.green() - grey.green()) * blend),
                       int(grey.blue() + (blue.blue() - grey.blue()) * blend))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(x, y, width, height), width / 2, width / 2)
        knob = width - 4
        p.setBrush(QColor(0, 0, 0, 40))
        p.drawEllipse(QRectF(x + 2, y + 3 + self._knob * (height - knob - 4), knob, knob))  # its shadow
        p.setBrush(QColor("white"))
        p.drawEllipse(QRectF(x + 2, y + 2 + self._knob * (height - knob - 4), knob, knob))
        font = QFont()
        font.setPixelSize(10)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor(self.BLUE) if self.on else QColor("#6c7086"))
        letters = "MIXER"
        top = y + height + 14
        for index, letter in enumerate(letters):
            p.drawText(QRectF(0, top + index * 12, self.width(), 12), int(Qt.AlignmentFlag.AlignHCenter), letter)
        p.end()


def fit_to_screen(window, width, height):
    """Size a window to width x height, but never bigger than the screen it's on (owner, 25 Nov: "make sure stuff doesn't
    get cut off on the right side of the screen"), and keep it fully on that screen."""
    from PySide6.QtGui import QGuiApplication
    screen = window.screen() if window.screen() is not None else QGuiApplication.primaryScreen()
    if screen is None:
        window.resize(width, height)
        return
    room = screen.availableGeometry()
    window.resize(min(width, room.width() - 20), min(height, room.height() - 60))
    frame = window.frameGeometry()
    x = min(max(frame.x(), room.left()), room.right() - frame.width())
    y = min(max(frame.y(), room.top()), room.bottom() - frame.height())
    window.move(max(room.left(), x), max(room.top(), y))


def place_beside(window, keep_clear):
    """Put a window that stays open beside its song where it covers the least of ``keep_clear`` (the waveform), so a
    selection can still be dragged there (owner, 26 Dec 2026)."""
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtGui import QGuiApplication
    screen = keep_clear.screen() or QGuiApplication.primaryScreen()
    if screen is None:
        return
    room = screen.availableGeometry()
    wave = QRect(keep_clear.mapToGlobal(QPoint(0, 0)), keep_clear.size())
    width, height = min(window.width(), room.width() - 20), min(window.height(), room.height() - 60)
    window.resize(width, height)
    height += 32  # the title bar
    right, bottom = room.right() - width - 8, room.bottom() - height - 8
    middle = room.left() + (room.width() - width) // 2
    spots = [(right, room.top() + 8), (right, bottom), (middle, room.top() + 8), (middle, bottom)]

    def covered(spot):
        over = QRect(max(room.left(), spot[0]), max(room.top(), spot[1]), width, height).intersected(wave)
        return over.width() * over.height() if over.isValid() else 0
    x, y = min(spots, key=covered)
    window.move(max(room.left(), x), max(room.top(), y))
