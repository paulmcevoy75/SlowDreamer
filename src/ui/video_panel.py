import logging
import time

from PySide6.QtCore import Qt, QUrl, QPoint, QRect, QRectF, QSize, QSizeF, QTimer, Signal
from PySide6.QtGui import QImage, QPainter, QPen, QColor, QOffscreenSurface, QOpenGLContext, QSurfaceFormat, QTransform
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput, QMediaMetaData
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtOpenGL import (
    QOpenGLFramebufferObject, QOpenGLShader, QOpenGLShaderProgram, QOpenGLTexture,
    QOpenGLVersionFunctionsFactory, QOpenGLVersionProfile,
)
from PySide6.QtWidgets import QFrame, QGraphicsScene, QGraphicsView, QWidget, QVBoxLayout
import numpy as np

log = logging.getLogger("slowdreamer")

_VERTEX = """#version 130
out vec2 uv;
void main() {
    vec2 p = vec2(float(gl_VertexID & 1), float((gl_VertexID >> 1) & 1));
    uv = vec2(p.x, 1.0 - p.y);
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
"""
_FRAGMENT = """#version 130
in vec2 uv;
out vec4 color;
uniform sampler2D image;
uniform vec2 texel;
void main() {
    vec3 c = texture(image, uv).rgb;
    vec3 n = texture(image, uv + vec2(0.0, -texel.y)).rgb + texture(image, uv + vec2(0.0, texel.y)).rgb
           + texture(image, uv + vec2(-texel.x, 0.0)).rgb + texture(image, uv + vec2(texel.x, 0.0)).rgb;
    color = vec4(clamp(c * 2.0 - n * 0.25, 0.0, 1.0), 1.0);
}
"""


class GpuSharpener:
    """Sharpens frames on the graphics card, costing almost no processor time."""

    def __init__(self):
        self.surface = QOffscreenSurface()
        self.surface.setFormat(QSurfaceFormat.defaultFormat())
        self.surface.create()
        self.context = QOpenGLContext()
        self.context.setFormat(self.surface.format())
        if not self.context.create() or not self.context.makeCurrent(self.surface):
            raise RuntimeError("no OpenGL context")
        profile = QOpenGLVersionProfile()
        profile.setVersion(2, 1)
        self.gl = QOpenGLVersionFunctionsFactory.get(profile, self.context)
        if self.gl is None or not self.gl.initializeOpenGLFunctions():
            raise RuntimeError("no OpenGL functions")
        self.program = QOpenGLShaderProgram()
        if not (self.program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, _VERTEX)
                and self.program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, _FRAGMENT)
                and self.program.link()):
            raise RuntimeError(self.program.log())
        self.fbo = None
        self.texture = None
        self.texture_size = None

    def sharpen(self, image: QImage) -> QImage:
        rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
        width, height = rgba.width(), rgba.height()
        if not self.context.makeCurrent(self.surface):
            raise RuntimeError("OpenGL context lost")
        if self.fbo is None or self.fbo.width() != width or self.fbo.height() != height:
            self.fbo = QOpenGLFramebufferObject(width, height)
        if self.texture is not None:
            self.texture.destroy()
        self.texture = QOpenGLTexture(rgba, QOpenGLTexture.MipMapGeneration.DontGenerateMipMaps)
        self.texture.setMinificationFilter(QOpenGLTexture.Filter.Nearest)
        self.texture.setMagnificationFilter(QOpenGLTexture.Filter.Nearest)
        self.texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
        self.fbo.bind()
        self.gl.glViewport(0, 0, width, height)
        self.program.bind()
        self.texture.bind(0)
        self.program.setUniformValue("image", 0)
        self.program.setUniformValue("texel", 1.0 / width, 1.0 / height)
        self.gl.glDrawArrays(0x0005, 0, 4)  # GL_TRIANGLE_STRIP
        self.texture.release()
        self.program.release()
        result = self.fbo.toImage()
        self.fbo.release()
        return result


_gpu = None
_gpu_failed = False


def _sharpen_cpu(image: QImage) -> QImage:
    """Fallback for computers without usable OpenGL."""
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = rgba.width(), rgba.height()
    if width < 3 or height < 3:
        return rgba
    bits = rgba.constBits()
    pixels = np.frombuffer(bits, dtype=np.uint8).reshape(height, rgba.bytesPerLine())[:, :width * 4]
    pixels = pixels.reshape(height, width, 4)
    rgb = pixels[:, :, :3].astype(np.int16)
    out = rgb.copy()
    centre = rgb[1:-1, 1:-1]
    neighbours = rgb[:-2, 1:-1] + rgb[2:, 1:-1] + rgb[1:-1, :-2] + rgb[1:-1, 2:]
    out[1:-1, 1:-1] = centre * 2 - (neighbours >> 2)
    result = np.empty((height, width, 4), dtype=np.uint8)
    np.clip(out, 0, 255, out=out)
    result[:, :, :3] = out
    result[:, :, 3] = 255
    return QImage(result.data, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()


def sharpen(image: QImage) -> QImage:
    """Light sharpening: on the graphics card when possible."""
    global _gpu, _gpu_failed
    if image.isNull():
        return QImage()
    if not _gpu_failed:
        try:
            if _gpu is None:
                _gpu = GpuSharpener()
            return _gpu.sharpen(image)
        except Exception as error:
            log.warning("Graphics-card sharpening unavailable, using the processor: %s", error)
            _gpu_failed = True
    return _sharpen_cpu(image)


class _Overlay(QWidget):
    """Selection, buttons and hint over the moving picture. Shown only while there is something to draw, because
    while shown it is repainted with every video frame."""

    def __init__(self, surface):
        super().__init__(surface)
        self.surface = surface
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        painter = QPainter(self)
        self.surface._paint_overlays(painter)


class VideoSurface(QWidget):
    """Video with freeform zoom: left drag selects, right drag moves.

    Qt draws the moving picture itself (a QGraphicsVideoItem in a child view): turning each frame into a QImage
    in Python held Python's lock for 20-30 ms a frame (up to 250 ms on a busy computer), and the sound callback
    waited behind it, so a video crackled and stuttered during analysis (owner, 14 Nov). Zoom is the view's
    scale; still pictures (album covers), the loading spinner and sharpening are painted here. Sharpening a playing
    video means turning every frame into an image, so it happens only while no analysis is running (owner, 15 Nov:
    "sharpen seemed to work well in the past"); during analysis the plain picture plays smoothly instead."""
    cropChanged = Signal(bool)
    firstFrame = Signal()

    HINT = "Left drag: zoom   •   Right drag: move   •   Wheel: zoom   •   Ctrl+Z / Ctrl+Y: back / forward   •   Esc or X: full picture"

    def __init__(self, parent=None):
        super().__init__(parent)
        self._generation = 0
        self._image = QImage()          # a still picture (album cover); video frames are never turned into images
        self._frame_size = None         # the video's picture size, once its first frame has arrived
        self._item = None
        self._playing = False
        self._busy = False              # analysis or other background work running: no sharpening while playing
        self._crop = None
        self._pending_crop = None
        self._selection = None
        self._drag_origin = None
        self._move_origin = None
        self._hover_point = None
        self._history = []
        self._future = []
        self._last_wheel = 0.0
        self._sharpen_enabled = False
        self._sharpened_crop = QImage()
        self._sharpen_due = False
        self._loading = False
        self._loading_text = "Loading video…"
        self._spinner_angle = 0
        self._spinner_timer = QTimer(self)
        self._spinner_timer.setInterval(45)
        self._spinner_timer.timeout.connect(self._advance_spinner)
        self._hint_until = 0.0
        self._hint_timer = QTimer(self)
        self._hint_timer.setSingleShot(True)
        self._hint_timer.timeout.connect(self.update)
        self.scene = QGraphicsScene(self)
        self.video_view = QGraphicsView(self.scene, self)
        self.video_view.setFrameShape(QFrame.Shape.NoFrame)
        self.video_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.video_view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.video_view.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.video_view.setBackgroundBrush(QColor("#08090d"))
        self.video_view.setInteractive(False)
        self.video_view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.video_view.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.video_view.viewport().setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.video_view.hide()
        self.overlay = _Overlay(self)
        self.overlay.hide()
        self.setMouseTracking(True)
        self.setMinimumSize(200, 80)

    # ----- the player's picture ---------------------------------------------
    def attach(self, player):
        """A new player: a new picture item, so a late frame from an earlier player can't land here."""
        self.detach()
        self._generation += 1
        generation = self._generation
        item = QGraphicsVideoItem()
        item.setAspectRatioMode(Qt.AspectRatioMode.IgnoreAspectRatio)
        self.scene.addItem(item)
        self._item = item
        player.setVideoOutput(item)

        def on_frame(frame):
            if generation == self._generation:
                self._frame_arrived(frame)
        item.videoSink().videoFrameChanged.connect(on_frame)

    def detach(self):
        self._generation += 1
        if self._item is not None:
            self.scene.removeItem(self._item)
            self._item.deleteLater()
            self._item = None
        self._frame_size = None
        self._layout()

    @property
    def sink(self):
        return self._item.videoSink() if self._item is not None else None

    def _frame_arrived(self, frame):
        """Called for every frame, so it does almost nothing: the picture itself is Qt's business."""
        size = frame.size()
        if size.isEmpty():
            return
        first = self._frame_size is None
        if first or size != self._frame_size:
            self._frame_size = QSize(size)
            self._item.setSize(QSizeF(size))
            if self._pending_crop is not None:
                region, self._pending_crop = self._pending_crop, None
                self.set_normalized_crop(region)
            if self._loading:
                self.set_loading(False)
            self._layout()
            self.update()
        if self._sharpen_enabled and (not self._playing or not self._busy) and not self._sharpen_due:
            # Sharpen the new frame once things settle (one at a time, so frames never pile up).
            self._sharpen_due = True
            QTimer.singleShot(0, self._sharpen_now)
        if first:
            self.firstFrame.emit()

    def set_playing(self, playing):
        playing = bool(playing)
        if playing == self._playing:
            return
        self._playing = playing
        self._refresh_sharpened()
        self._layout()
        self.update()

    def set_busy(self, busy):
        """Background work started or stopped: sharpening while playing pauses for it."""
        busy = bool(busy)
        if busy == self._busy:
            return
        self._busy = busy
        self._refresh_sharpened()
        self._layout()
        self.update()

    def reset(self):
        self._generation += 1
        self._image = QImage()
        self._frame_size = None
        self._crop = None
        self._pending_crop = None
        self._sharpen_enabled = False
        self._sharpened_crop = QImage()
        self._selection = None
        self._drag_origin = None
        self._move_origin = None
        self._history = []
        self._future = []
        self._layout()
        self.update()

    def show_still(self, image):
        self.detach()
        self.reset()
        self.set_loading(False)
        self._image = image
        self.update()

    def set_loading(self, loading, text="Loading video…"):
        self._loading_text = text
        if bool(loading) == self._loading:
            self.update()
            return
        self._loading = bool(loading)
        self._spinner_angle = 0
        if self._loading:
            self._spinner_timer.start()
        else:
            self._spinner_timer.stop()
        self._layout()
        self.update()

    @property
    def has_frame(self):
        return self._frame_size is not None or not self._image.isNull()

    @property
    def is_zoomed(self):
        return self._crop is not None

    def _advance_spinner(self):
        self._spinner_angle = (self._spinner_angle + 30) % 360
        self.update()

    def _full_rect(self):
        """The whole picture, in its own pixels."""
        if self._frame_size is not None:
            return QRect(QPoint(0, 0), self._frame_size)
        return self._image.rect()

    def _current_image(self):
        """The picture now showing as a QImage: only for sharpening, as it is slow for video."""
        if self._frame_size is None:
            return self._image
        sink = self.sink
        frame = sink.videoFrame() if sink is not None else None
        return frame.toImage() if frame is not None and frame.isValid() else QImage()

    def _sharpen_now(self):
        self._sharpen_due = False
        self._refresh_sharpened()
        self._layout()
        self.update()

    def _refresh_sharpened(self):
        self._sharpened_crop = QImage()
        if not self._sharpen_enabled or not self.has_frame:
            return
        if self._frame_size is not None and self._playing and self._busy:
            return  # during analysis, sharpening every frame made the sound crackle; plain picture until it's done
        image = self._current_image()
        if not image.isNull():
            self._sharpened_crop = sharpen(image.copy(self._source_rect()))

    def _showing_video(self):
        """Is Qt's own picture showing (rather than a still, a sharpened frame or the spinner)?"""
        return self._frame_size is not None and not self._loading and self._sharpened_crop.isNull()

    def _overlays_wanted(self):
        hovered = self._hover_point is not None and self._content_rect().contains(self._hover_point)
        return self._selection is not None or hovered or time.monotonic() < self._hint_until

    def _layout(self):
        """Place Qt's picture over the content area, scaled so the zoomed region fills it."""
        video = self._showing_video()
        if video:
            content = self._content_rect()
            source = self._source_rect()
            self.video_view.setGeometry(content)
            self.video_view.setSceneRect(QRectF(source))
            self.video_view.setTransform(QTransform.fromScale(content.width() / max(1, source.width()),
                                                               content.height() / max(1, source.height())))
        self.video_view.setVisible(video)
        overlay = video and self._overlays_wanted()
        if overlay:
            self.overlay.setGeometry(self.rect())
            self.overlay.raise_()
        self.overlay.setVisible(overlay)

    def update(self):
        super().update()
        if self.overlay.isVisible() != (self._showing_video() and self._overlays_wanted()):
            self._layout()
        if self.overlay.isVisible():
            self.overlay.update()

    def resizeEvent(self, event):
        self._layout()
        super().resizeEvent(event)

    @property
    def normalized_crop(self):
        if self._crop is None:
            return self._pending_crop
        full = self._full_rect()
        width = max(1, full.width())
        height = max(1, full.height())
        return [
            self._crop.x() / width, self._crop.y() / height,
            self._crop.width() / width, self._crop.height() / height,
        ]

    def set_normalized_crop(self, region):
        if not region or len(region) != 4:
            return
        full = self._full_rect()
        if full.isEmpty():
            self._pending_crop = [float(value) for value in region]
            return
        x, y, width, height = (float(value) for value in region)
        self._crop = QRect(
            round(x * full.width()), round(y * full.height()),
            max(1, round(width * full.width())),
            max(1, round(height * full.height())),
        ).intersected(full)
        self._pending_crop = None
        self._refresh_sharpened()
        self.cropChanged.emit(True)
        self._layout()
        self.update()

    def _set_crop(self, crop, remember=True):
        if remember:
            self._history.append(self._crop)
            self._future = []
        self._crop = crop
        self._refresh_sharpened()
        self.cropChanged.emit(crop is not None)
        self._layout()
        self.update()

    def undo_zoom(self):
        if self._history:
            self._future.append(self._crop)
            self._set_crop(self._history.pop(), remember=False)

    def redo_zoom(self):
        if self._future:
            self._history.append(self._crop)
            self._set_crop(self._future.pop(), remember=False)

    def clear_crop(self):
        self._pending_crop = None
        if self._crop is not None:
            self._set_crop(None)

    def set_sharpen_enabled(self, enabled):
        self._sharpen_enabled = bool(enabled)
        self._refresh_sharpened()
        self._layout()
        self.update()

    # ----- geometry ---------------------------------------------------------
    def _source_rect(self):
        return self._crop if self._crop is not None else self._full_rect()

    def _content_rect(self):
        source = self._source_rect()
        if not self.has_frame or self.width() <= 0 or self.height() <= 0 or source.isEmpty():
            return self.rect()
        scale = min(self.width() / source.width(), self.height() / source.height())
        width = max(1, round(source.width() * scale))
        height = max(1, round(source.height() * scale))
        return QRect((self.width() - width) // 2, (self.height() - height) // 2, width, height)

    def _make_selection(self, start, end, bounds):
        x = max(bounds.left(), min(bounds.right(), end.x()))
        y = max(bounds.top(), min(bounds.bottom(), end.y()))
        return QRect(min(start.x(), x), min(start.y(), y), max(1, abs(x - start.x())), max(1, abs(y - start.y())))

    def _sharpen_button_rect(self):
        bounds = self._content_rect()
        return QRect(bounds.left() + 12, bounds.top() + 34, 124, 30)

    def _close_button_rect(self):
        bounds = self._content_rect()
        return QRect(max(bounds.left() + 8, bounds.right() - 44), bounds.top() + 34, 36, 36)

    def _control_at(self, point):
        if self._sharpen_button_rect().contains(point):
            return "sharpen"
        if self._crop is not None and self._close_button_rect().contains(point):
            return "close"
        return None

    # ----- painting ---------------------------------------------------------
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#08090d"))
        if self._loading:
            center = self.rect().center()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            for index in range(12):
                painter.save()
                painter.translate(center)
                painter.rotate((self._spinner_angle + index * 30) % 360)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(137, 220, 235, 45 + int(210 * ((index + 1) / 12))))
                painter.drawEllipse(QRect(0, -31, 6, 12))
                painter.restore()
            painter.setPen(QColor("#cdd6f4"))
            painter.drawText(QRect(0, center.y() + 43, self.width(), 28), Qt.AlignmentFlag.AlignHCenter, self._loading_text)
            if self._image.isNull():
                return
        if self._showing_video():
            return  # Qt's picture, with the overlay widget above it
        if not self._sharpened_crop.isNull():
            image = self._sharpened_crop
        elif not self._image.isNull():
            image = self._image.copy(self._crop) if self._crop is not None else self._image
        else:
            return
        painter.drawImage(self._content_rect(), image)
        self._paint_overlays(painter)

    def _paint_overlays(self, painter):
        if self._selection is not None:
            painter.setPen(QPen(QColor("white"), 1, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self._selection)
        hovered = self._hover_point is not None and self._content_rect().contains(self._hover_point)
        if hovered and self._drag_origin is None and self._move_origin is None:
            sharpen_rect = self._sharpen_button_rect()
            painter.setPen(QPen(QColor("#89dceb" if self._sharpen_enabled else "#6c7086"), 1))
            painter.setBrush(QColor(20, 20, 28, 220))
            painter.drawRoundedRect(sharpen_rect, 6, 6)
            painter.setPen(QColor("#89dceb" if self._sharpen_enabled else "#cdd6f4"))
            painter.drawText(sharpen_rect, Qt.AlignmentFlag.AlignCenter, f"Sharpen: {'On' if self._sharpen_enabled else 'Off'}")
            if self._crop is not None:
                close_rect = self._close_button_rect()
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(QPen(QColor("white"), 2))
                painter.setBrush(QColor(20, 20, 28, 205))
                painter.drawEllipse(close_rect)
                inset = close_rect.adjusted(11, 11, -11, -11)
                painter.drawLine(inset.topLeft(), inset.bottomRight())
                painter.drawLine(inset.topRight(), inset.bottomLeft())
        if time.monotonic() < self._hint_until:
            strip = QRect(0, 0, self.width(), 24)
            painter.fillRect(strip, QColor(10, 11, 17, 190))
            painter.setPen(QColor("#cdd6f4"))
            painter.drawText(strip, Qt.AlignmentFlag.AlignCenter, self.HINT)

    # ----- mouse ------------------------------------------------------------
    def _update_cursor(self, point):
        if not self.has_frame:
            self.unsetCursor()
        elif self._control_at(point):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        elif not self._content_rect().contains(point):
            self.setCursor(Qt.CursorShape.ArrowCursor)
        else:
            self.setCursor(Qt.CursorShape.CrossCursor)

    def _show_hint(self):
        if not self.has_frame:
            return
        self._hint_until = time.monotonic() + 3.0
        self._hint_timer.start(3050)

    def leaveEvent(self, event):
        # A drag keeps going outside the picture until the button is released.
        if self._drag_origin is None and self._move_origin is None:
            self._hover_point = None
            self.unsetCursor()
            self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event):
        point = event.position().toPoint()
        self._hover_point = point
        self._show_hint()
        if self._drag_origin is not None:
            self._selection = self._make_selection(self._drag_origin, point, self._content_rect())
        elif self._move_origin is not None:
            start_point, start_crop = self._move_origin
            full = self._full_rect()
            scale = start_crop.width() / max(1, self._content_rect().width())
            delta = point - start_point
            x = round(start_crop.x() - delta.x() * scale)
            y = round(start_crop.y() - delta.y() * scale)
            x = max(0, min(full.width() - start_crop.width(), x))
            y = max(0, min(full.height() - start_crop.height(), y))
            self._crop = QRect(x, y, start_crop.width(), start_crop.height())
            self._refresh_sharpened()
            self._layout()
        else:
            self._update_cursor(point)
        self.update()

    def mousePressEvent(self, event):
        if not self.has_frame:
            return
        point = event.position().toPoint()
        self._hover_point = point
        if event.button() == Qt.MouseButton.RightButton:
            if self._crop is not None:
                self._history.append(QRect(self._crop))
                self._future = []
                self._move_origin = (point, QRect(self._crop))
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        control = self._control_at(point)
        if control == "sharpen":
            self.set_sharpen_enabled(not self._sharpen_enabled)
        elif control == "close":
            self.clear_crop()
        elif self._content_rect().contains(point):
            self._drag_origin = point
            self._selection = None
        self.update()

    def mouseReleaseEvent(self, event):
        point = event.position().toPoint()
        if event.button() == Qt.MouseButton.RightButton and self._move_origin is not None:
            self._move_origin = None
            self.cropChanged.emit(True)
        elif event.button() == Qt.MouseButton.LeftButton and self._drag_origin is not None:
            selection = self._selection
            content = self._content_rect()
            source = self._source_rect()
            self._drag_origin = None
            self._selection = None
            if selection is not None and selection.width() >= 8 and selection.height() >= 8:
                scale_x = source.width() / max(1, content.width())
                scale_y = source.height() / max(1, content.height())
                crop = QRect(
                    source.x() + round((selection.x() - content.x()) * scale_x),
                    source.y() + round((selection.y() - content.y()) * scale_y),
                    max(1, round(selection.width() * scale_x)),
                    max(1, round(selection.height() * scale_y)),
                ).intersected(self._full_rect())
                if crop.width() >= 8 and crop.height() >= 8:
                    self._set_crop(crop)
        else:
            return
        self._hover_point = point if self.rect().contains(point) else None
        self._update_cursor(point)
        self.update()

    def wheelEvent(self, event):
        if not self.has_frame:
            return
        steps = event.angleDelta().y() / 120.0
        if not steps:
            return
        source = self._source_rect()
        content = self._content_rect()
        full = self._full_rect()
        point = event.position().toPoint()
        fx = max(0.0, min(1.0, (point.x() - content.x()) / max(1, content.width())))
        fy = max(0.0, min(1.0, (point.y() - content.y()) / max(1, content.height())))
        # Same proportions as the current view; the point under the pointer stays put.
        factor = 1.25 ** (-steps)
        width = source.width() * factor
        height = source.height() * factor
        now = time.monotonic()
        remember = now - self._last_wheel > 0.6
        self._last_wheel = now
        if width >= full.width() or height >= full.height():
            if self._crop is not None:
                self._set_crop(None, remember)
            return
        if width < 8 or height < 8:
            return
        x = source.x() + (source.width() - width) * fx
        y = source.y() + (source.height() - height) * fy
        x = max(0, min(full.width() - width, x))
        y = max(0, min(full.height() - height, y))
        self._set_crop(QRect(round(x), round(y), round(width), round(height)), remember)
        event.accept()


class VideoPanel(QWidget):
    """Video display synced to the audio engine."""
    cropChanged = Signal(bool)
    decodeFailed = Signal(str)
    stillNoPicture = Signal()
    ready = Signal()

    NUDGE_MS = 6000
    RETRY_MS = 15000
    HINT_MS = 40000

    def __init__(self):
        super().__init__()
        self.player = None
        self.audio_out = None
        self.view = VideoSurface(self)
        self.view.cropChanged.connect(self.cropChanged)
        self.view.firstFrame.connect(self._on_first_frame)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view)
        self.setMinimumHeight(80)
        self._playback_rate = 1.0
        self._rate_nudge = 1.0
        self._quiet_until = 0.0
        self._last_audio_seconds = 0.0
        self._priming = False
        self._failed = False
        self._pending_seek = None
        self._seek_timer = QTimer(self)
        self._seek_timer.setSingleShot(True)
        self._seek_timer.setInterval(15)
        self._seek_timer.timeout.connect(self._apply_seek)
        self._nudge_timer = QTimer(self)
        self._nudge_timer.setSingleShot(True)
        self._nudge_timer.timeout.connect(self._nudge)
        self._hint_timer = QTimer(self)
        self._hint_timer.setSingleShot(True)
        self._hint_timer.timeout.connect(self.stillNoPicture)
        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(self._retry)
        self._source = None

    def _destroy_player(self):
        if self.player is None:
            return
        player, audio = self.player, self.audio_out
        self.player = self.audio_out = None
        player.errorOccurred.disconnect(self._on_error)
        player.mediaStatusChanged.disconnect(self._on_status)
        player.stop()
        player.setVideoOutput(None)
        player.setAudioOutput(None)
        self.view.detach()
        for item in (player, audio):
            item.deleteLater()

    def _create_player(self):
        # A new player per video: nothing carries over from the previous one.
        self._destroy_player()
        self.player = QMediaPlayer(self)
        self.audio_out = QAudioOutput(self)
        self.audio_out.setMuted(True)
        self.player.setAudioOutput(self.audio_out)
        self.view.attach(self.player)  # Qt draws the frames itself: no Python per frame
        self.player.errorOccurred.connect(self._on_error)
        self.player.mediaStatusChanged.connect(self._on_status)

    @property
    def frame_duration(self):
        if self.player is None:
            return 1.0 / 30.0
        rate = self.player.metaData().value(QMediaMetaData.Key.VideoFrameRate)
        try:
            rate = float(rate)
        except (TypeError, ValueError):
            rate = 0.0
        return 1.0 / rate if rate > 1 else 1.0 / 30.0

    def load(self, path: str):
        self._last_audio_seconds = 0.0
        self._priming = False
        self._failed = False
        self._pending_seek = None
        self.view.reset()
        self.view.set_loading(True)
        self.view.repaint()
        self._source = path
        self._create_player()
        self._nudge_timer.start(self.NUDGE_MS)
        self._retry_timer.start(self.RETRY_MS)
        self._hint_timer.start(self.HINT_MS)
        self.player.setSource(QUrl.fromLocalFile(path))

    def _retry(self):
        """Still nothing: start over once with a brand new player."""
        if self.view.has_frame or self._source is None:
            return
        log.info("No picture yet from %s: retrying with a new player", self._source)
        self._priming = False
        self._create_player()
        self.player.setSource(QUrl.fromLocalFile(self._source))
        self._nudge_timer.start(self.NUDGE_MS)

    def show_still(self, image):
        """Show a picture with no playback: an album cover."""
        self.unload()
        self.view.show_still(image)

    def unload(self):
        self._stop_waiting()
        self._priming = False
        self._source = None
        self._destroy_player()
        self.view.set_loading(False)
        self.view.reset()

    def show_busy(self, text):
        self.view.set_loading(True, text)

    def cancel_waiting(self):
        """Another way of showing this video is on its way: stop trying this one."""
        self._stop_waiting()
        self._priming = False
        self._source = None
        self._destroy_player()

    def _stop_waiting(self):
        self._nudge_timer.stop()
        self._retry_timer.stop()
        self._hint_timer.stop()

    def _nudge(self):
        """Slow is not broken: ask the player for a frame again and keep waiting."""
        if self.view.has_frame or self.player is None:
            return
        self.view.set_loading(True, "Still loading…")
        self._priming = True
        self.player.setPlaybackRate(1.0)
        self.player.play()
        self._nudge_timer.start(self.NUDGE_MS)

    def _fail(self, reason):
        self._stop_waiting()
        self._priming = False
        self.view.set_loading(False)
        if not self._failed:
            self._failed = True
            if self.player is not None:
                self.player.pause()
            self.decodeFailed.emit(reason)

    def _on_error(self, _error=None, message=""):
        self._fail(message or "The video could not be played.")

    def _on_status(self, status):
        if status == QMediaPlayer.MediaStatus.InvalidMedia:
            self._fail("The video could not be opened.")
        elif status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            if not self.view.has_frame and not self._priming:
                # Some backends only deliver a picture once playing: play muted
                # until the first frame arrives, then pause on it.
                self._priming = True
                self.player.setPlaybackRate(1.0)
                self.player.play()

    def _on_first_frame(self):
        self._stop_waiting()
        if self._priming and self.player is not None:
            self._priming = False
            self.player.pause()
            self.player.setPlaybackRate(self._playback_rate)
            self.player.setPosition(int(self._last_audio_seconds * 1000))
        self.ready.emit()

    # Keeping the picture with the sound (owner, 14 Nov: "glitching" during analysis): a busy computer lets the
    # picture fall a few tenths behind, and jumping back into step every time it passed 0.45 s made it jump over
    # and over (each jump costs the decoder more time). Small differences are now caught up by playing the picture
    # a little faster or slower; it only jumps when more than a second out, or when the sound itself jumped.
    CATCH_UP = 0.5          # rate change per second of difference, up to MAX_NUDGE
    MAX_NUDGE = 0.15
    JUMP_PLAYING = 1.0
    JUMP_PAUSED = 0.45
    QUIET_AFTER_JUMP = 1.5

    def sync(self, seconds: float, playing: bool):
        if self.player is None or self._priming or self._failed:
            return
        now = time.monotonic()
        current = self.player.position() / 1000.0
        drift = current - seconds  # above 0: the picture is ahead
        jumped = seconds + 0.05 < self._last_audio_seconds or seconds > self._last_audio_seconds + 1.5
        settled = now >= self._quiet_until
        if jumped or (settled and abs(drift) > (self.JUMP_PLAYING if playing else self.JUMP_PAUSED)):
            self.player.setPosition(int(seconds * 1000))
            self._quiet_until = now + self.QUIET_AFTER_JUMP
            self._set_nudge(1.0)
        elif playing and settled:
            if abs(drift) > 0.06:
                self._set_nudge(1.0 - max(-self.MAX_NUDGE, min(self.MAX_NUDGE, drift * self.CATCH_UP)))
            elif abs(drift) < 0.03:
                self._set_nudge(1.0)
        self._last_audio_seconds = seconds
        self.view.set_playing(playing)
        if playing and self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            self.player.play()
        elif not playing and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()

    def seek(self, seconds: float):
        """Seek, coalescing rapid calls (scrubbing) so the decoder shows each frame."""
        self._last_audio_seconds = max(0.0, seconds)
        self._pending_seek = max(0, int(round(seconds * 1000)))
        if not self._seek_timer.isActive():
            self._apply_seek()
            self._seek_timer.start()

    def _apply_seek(self):
        if self._pending_seek is not None and not self._priming and self.player is not None:
            self.player.setPosition(self._pending_seek)
            self._pending_seek = None
            self._quiet_until = time.monotonic() + self.QUIET_AFTER_JUMP

    def _set_nudge(self, factor):
        self._rate_nudge = factor
        self._apply_rate()

    def _apply_rate(self):
        if self._priming or self.player is None:
            return
        rate = max(0.1, min(2.0, self._playback_rate * self._rate_nudge))
        if abs(self.player.playbackRate() - rate) > 0.004:
            self.player.setPlaybackRate(rate)

    def set_playback_rate(self, rate: float):
        self._playback_rate = max(0.1, min(2.0, rate))
        self._apply_rate()
