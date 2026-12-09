"""A YouTube browser with practice controls (speed, A-B loop).

Videos stream in YouTube's own player inside an embedded browser; nothing is
downloaded. Speed and looping drive the page's video element directly, so
pitch is preserved by the browser when slowing down.
"""

import json

import shiboken6
import time
import zlib

import numpy as np
from PySide6.QtCore import Qt, QTimer, QUrl, QUrlQuery
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QMainWindow, QMenu, QPushButton, QVBoxLayout, QWidget,
)

from src.core.system import app_data_dir
from src.ui.waveform_widget import SECTION_COLOR, WaveformWidget
from src.ui.widgets import ResetSlider, fit_to_screen, format_time

HOME = "https://www.youtube.com/"
WORLD = QWebEngineScript.ScriptWorldId.ApplicationWorld.value

# Runs in an isolated world on every page; keeps our speed/loop applied as
# YouTube swaps videos without reloading the page.
CONTROLLER_JS = """
(function () {
  if (window.__sd) return;
  const sd = window.__sd = {rate: null, a: null, b: null};
  sd.video = () => document.querySelector('video.html5-main-video') || document.querySelector('video');
  sd.levels = [];
  sd.state = () => {
    const v = sd.video();
    if (!v) return null;
    const levels = sd.levels;
    sd.levels = [];
    return {t: v.currentTime, d: v.duration || 0, rate: v.playbackRate, levels: levels};
  };
  // How loud the video is right now, for the timeline. A copy of the live sound goes to a meter
  // and nowhere else: the player's own sound is untouched, and nothing is recorded or saved.
  sd.listen = () => {
    const v = sd.video();
    if (!v || sd.meterFailed === v.currentSrc) return;
    const m = sd.meter;
    if (m && m.video === v && m.stream.getAudioTracks().some(t => t.readyState === 'live')) {
      if (m.ctx.state === 'suspended' && !v.paused) m.ctx.resume();
      return;
    }
    if (v.readyState < 2 || !v.captureStream) return;
    try {
      const stream = v.captureStream();
      if (!stream.getAudioTracks().length) return;
      if (m) m.ctx.close();
      const ctx = new AudioContext();
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 2048;
      ctx.createMediaStreamSource(stream).connect(analyser);
      sd.meter = {video: v, stream: stream, ctx: ctx, analyser: analyser, data: new Float32Array(2048)};
    } catch (e) {
      sd.meterFailed = v.currentSrc;
    }
  };
  sd.sample = () => {
    const v = sd.video(), m = sd.meter;
    if (!v || !m || m.video !== v || v.paused || v.seeking || document.querySelector('.ad-showing')) return;
    m.analyser.getFloatTimeDomainData(m.data);
    let lo = 0, hi = 0;
    for (const x of m.data) { if (x < lo) lo = x; if (x > hi) hi = x; }
    if (hi - lo < 1e-5 || sd.levels.length > 4000) return;
    sd.levels.push([Math.round(v.currentTime * 1000) / 1000, Math.round(lo * 10000) / 10000, Math.round(hi * 10000) / 10000]);
  };
  setInterval(() => {
    const v = sd.video();
    if (!v) return;
    if (sd.rate !== null && Math.abs(v.playbackRate - sd.rate) > 0.001) {
      v.preservesPitch = true;
      v.playbackRate = sd.rate;
    }
    if (sd.a !== null && sd.b !== null && sd.b > sd.a && (v.currentTime >= sd.b || v.currentTime < sd.a - 0.5)) {
      v.currentTime = sd.a;
    }
    sd.applyZoom();
    sd.overlay();
    sd.listen();
    sd.sample();
  }, 50);

  // Zoom: resize the video inside its own player, with the same controls as
  // local videos. A CSS transform turned the video black in this browser.
  sd.zoom = {s: 1, x: 0, y: 0};
  sd.history = [];
  sd.applyZoom = () => {
    const v = sd.video();
    if (!v) return;
    const z = sd.zoom;
    if (z.s <= 1.001) {
      if (sd.saved && sd.saved.video === v) {
        v.style.cssText = sd.saved.css;
        sd.saved.host.style.overflow = sd.saved.overflow;
        sd.saved = null;
      }
      return;
    }
    if (!sd.saved || sd.saved.video !== v) {
      const host = v.closest('.html5-video-player') || v.parentElement;
      sd.saved = {video: v, css: v.style.cssText, host: host, overflow: host.style.overflow};
      host.style.overflow = 'hidden';
      if (getComputedStyle(host).position === 'static') host.style.position = 'relative';
    }
    const box = sd.saved.host.getBoundingClientRect();
    const place = {position: 'absolute', width: (box.width * z.s) + 'px', height: (box.height * z.s) + 'px',
                   left: (box.width * z.x) + 'px', top: (box.height * z.y) + 'px', 'object-fit': 'contain'};
    for (const name in place) {
      if (v.style.getPropertyValue(name) !== place[name]) v.style.setProperty(name, place[name], 'important');
    }
  };
  sd.clamp = () => {
    const z = sd.zoom;
    z.x = Math.min(0, Math.max(1 - z.s, z.x));
    z.y = Math.min(0, Math.max(1 - z.s, z.y));
  };
  sd.remember = () => { sd.history.push({...sd.zoom}); };
  // Full screen: the player fills the window, leaving our controls showing.
  sd.fill = on => {
    const v = sd.video();
    if (!v) return;
    const host = v.closest('.html5-video-player') || v.parentElement;
    if (on && !sd.filled) {
      sd.filled = {host: host, css: host.style.cssText, overflow: document.documentElement.style.overflow};
      // YouTube's page would otherwise show over the player.
      const style = sd.filled.style = document.createElement('style');
      style.textContent = '*:not(.html5-video-player):not(.html5-video-player *) {visibility: hidden !important;}'
        + '.html5-video-player {visibility: visible !important;} html, body {background: #000 !important;}';
      document.head.appendChild(style);
      host.style.cssText += ';position:fixed !important;left:0 !important;top:0 !important;'
        + 'width:100vw !important;height:100vh !important;z-index:2147483000 !important;';
      document.documentElement.style.overflow = 'hidden';
    } else if (!on && sd.filled) {
      sd.filled.host.style.cssText = sd.filled.css;
      sd.filled.style.remove();
      document.documentElement.style.overflow = sd.filled.overflow;
      sd.filled = null;
    }
    window.dispatchEvent(new Event('resize'));
  };
  sd.resetZoom = () => { sd.zoom = {s: 1, x: 0, y: 0}; sd.applyZoom(); };
  sd.undoZoom = () => { if (sd.history.length) { sd.zoom = sd.history.pop(); sd.applyZoom(); } };
  sd.overlay = () => {
    const v = sd.video();
    if (!v) return null;
    const host = v.closest('.html5-video-player') || v.parentElement;
    let o = host.querySelector(':scope > .sd-zoom');
    if (o) return o;
    if (!document.getElementById('sd-zoom-style')) {
      // YouTube's small pop-out player has its own buttons (the X to close it): nothing may cover them.
      const style = document.createElement('style');
      style.id = 'sd-zoom-style';
      style.textContent = 'ytd-miniplayer .sd-zoom, .ytp-player-minimized .sd-zoom, .ytdMiniplayerComponentHost .sd-zoom {display: none !important;}';
      document.head.appendChild(style);
    }
    if (getComputedStyle(host).position === 'static') host.style.position = 'relative';
    o = document.createElement('div');
    o.className = 'sd-zoom';
    // Leave the bottom strip free for the player's own controls.
    o.style.cssText = 'position:absolute;left:0;right:0;top:0;bottom:64px;z-index:99;cursor:crosshair;';
    o.title = 'Left drag: zoom. Right drag: move. Wheel: zoom. Click: play or pause.';
    const mark = document.createElement('div');
    mark.style.cssText = 'position:absolute;border:1px dashed #fff;display:none;pointer-events:none;';
    o.appendChild(mark);
    let drag = null;
    o.addEventListener('contextmenu', e => { e.preventDefault(); e.stopPropagation(); });
    o.addEventListener('mousedown', e => {
      e.preventDefault(); e.stopPropagation();
      drag = {x: e.clientX, y: e.clientY, zx: sd.zoom.x, zy: sd.zoom.y, button: e.button, moved: false};
      if (e.button === 2) sd.remember();
    });
    window.addEventListener('mousemove', e => {
      if (!drag) return;
      const box = host.getBoundingClientRect();
      if (Math.abs(e.clientX - drag.x) + Math.abs(e.clientY - drag.y) > 4) drag.moved = true;
      if (drag.button === 2) {
        sd.zoom.x = drag.zx + (e.clientX - drag.x) / box.width;
        sd.zoom.y = drag.zy + (e.clientY - drag.y) / box.height;
        sd.clamp(); sd.applyZoom();
      } else if (drag.moved) {
        mark.style.display = 'block';
        mark.style.left = (Math.min(e.clientX, drag.x) - box.left) + 'px';
        mark.style.top = (Math.min(e.clientY, drag.y) - box.top) + 'px';
        mark.style.width = Math.abs(e.clientX - drag.x) + 'px';
        mark.style.height = Math.abs(e.clientY - drag.y) + 'px';
      }
    }, true);
    window.addEventListener('mouseup', e => {
      if (!drag) return;
      const start = drag;
      drag = null;
      mark.style.display = 'none';
      if (start.button !== 0) return;
      if (!start.moved) {
        // A plain click reaches whatever is underneath, such as Skip Ad.
        o.style.pointerEvents = 'none';
        const under = document.elementFromPoint(e.clientX, e.clientY);
        o.style.pointerEvents = '';
        if (under) under.click();
        return;
      }
      const width = Math.abs(e.clientX - start.x), height = Math.abs(e.clientY - start.y);
      if (width < 12 || height < 12) return;
      const box = host.getBoundingClientRect();
      sd.remember();
      const u = ((Math.min(e.clientX, start.x) - box.left) / box.width - sd.zoom.x) / sd.zoom.s;
      const w = ((Math.min(e.clientY, start.y) - box.top) / box.height - sd.zoom.y) / sd.zoom.s;
      // Keep the picture proportions: use the larger side of the rectangle.
      const fraction = Math.max(width / box.width, height / box.height) / sd.zoom.s;
      sd.zoom.s = Math.min(16, 1 / fraction);
      sd.zoom.x = -u * sd.zoom.s;
      sd.zoom.y = -w * sd.zoom.s;
      sd.clamp(); sd.applyZoom();
    }, true);
    o.addEventListener('wheel', e => {
      e.preventDefault(); e.stopPropagation();
      const box = host.getBoundingClientRect();
      const fx = (e.clientX - box.left) / box.width, fy = (e.clientY - box.top) / box.height;
      const z = sd.zoom;
      const s = Math.max(1, Math.min(16, z.s * Math.pow(1.25, -e.deltaY / 100)));
      z.x = fx - (fx - z.x) * s / z.s;
      z.y = fy - (fy - z.y) * s / z.s;
      z.s = s;
      if (s <= 1) { z.x = 0; z.y = 0; }
      sd.clamp(); sd.applyZoom();
    }, {passive: false});
    window.addEventListener('keydown', e => {
      if (e.key === 'Escape' && sd.zoom.s > 1) sd.resetZoom();
      if (e.ctrlKey && e.key === 'z') sd.undoZoom();
    }, true);
    host.appendChild(o);
    return o;
  };
})();
"""


_PROFILE = None


def _profile():
    """A persistent profile so YouTube sign-in and preferences are remembered.

    It is created once and kept for the whole session: Qt requires pages to be
    deleted before their profile.
    """
    global _PROFILE
    if _PROFILE is not None:
        return _PROFILE
    profile = _PROFILE = QWebEngineProfile("SlowDreamer")
    root = app_data_dir() / "web"
    profile.setPersistentStoragePath(str(root / "storage"))
    profile.setCachePath(str(root / "cache"))
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
    script = QWebEngineScript()
    script.setName("slowdreamer-controller")
    script.setSourceCode(CONTROLLER_JS)
    script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
    script.setWorldId(WORLD)
    script.setRunsOnSubFrames(False)
    profile.scripts().insert(script)
    return profile


class YouTubeTimeline(QWidget):
    """A strip in the YouTube window with the main program's loop and section controls.

    The video can't be read ahead of time, so the real shape is drawn in as it plays, over a faint
    placeholder. Only loudness is kept, in memory, while the window is open.
    """
    HEIGHT = 74
    RATE = 100  # shape points a second

    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedHeight(self.HEIGHT)
        self.setToolTip("Drag to loop. Click between markers to loop a section (Ctrl or Shift adds more). "
                        "Right-click to add or remove a marker. The wheel zooms, for short loops on long videos.")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        self.wave = WaveformWidget()
        self.wave.grab_playhead = False  # short loops are mostly made right where the music is
        self.wave.caption = "Timeline: drag to loop. The real shape fills in as the video plays."
        self._heard = {}  # (video, length) -> (quietest, loudest) so far, for each point
        self._shape_now = None
        self._drawn_at = 0.0
        self.wave.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.wave.set_message("Play a video to see its timeline")
        layout.addWidget(self.wave, 1)
        buttons = QVBoxLayout()
        buttons.setSpacing(2)
        self.btn_marker = QPushButton("Marker (S)")
        self.btn_marker.setToolTip("Add a section marker")
        self.btn_clear = QPushButton("Clear loop")
        buttons.addWidget(self.btn_marker)
        buttons.addWidget(self.btn_clear)
        layout.addLayout(buttons)

    def show_placeholder(self, duration, video_id):
        """A shape that looks like sound, the same each time for a video, so the strip shows what it is for."""
        rng = np.random.default_rng(zlib.crc32(str(video_id).encode("utf-8")))
        count = max(2, int(duration * self.RATE))
        points = max(2, int(duration / 1.5))
        level = np.interp(np.arange(count), np.linspace(0, count - 1, points), rng.uniform(0.15, 0.6, points))
        faint = (0.25 * level * rng.uniform(-1.0, 1.0, count)).astype(np.float32)
        lows, highs = self._heard.setdefault((video_id, count), (np.zeros(count, np.float32), np.zeros(count, np.float32)))
        self._shape_now = (faint, lows, highs)
        self.wave.set_audio(self._shape(), duration)

    def _shape(self):
        """The faint placeholder, with the real sound in place wherever it has been heard."""
        faint, lows, highs = self._shape_now
        heard = highs > lows
        shape = faint.copy()
        if heard.any():
            biggest = max(float(highs.max()), float(-lows.min()), 1e-3)
            shape[heard] = (np.where(np.arange(len(shape))[heard] % 2 == 0, highs[heard], lows[heard])) / biggest
        return shape

    def add_levels(self, levels):
        """Loudness just measured from the playing video: [(seconds, quietest, loudest)]."""
        if not levels or self._shape_now is None:
            return
        _faint, lows, highs = self._shape_now
        for seconds, low, high in levels:
            first = int(seconds * self.RATE)
            lows[max(0, first):max(0, first + 5)] = low
            highs[max(0, first):max(0, first + 5)] = high
        now = time.monotonic()
        if now - self._drawn_at >= 0.5:  # a few times a second is plenty, and keeps the main program's sound safe
            self._drawn_at = now
            self.wave.set_samples(self._shape())


class YouTubeWindow(QMainWindow):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("YouTube – SlowDreamer")
        fit_to_screen(self, 1280, 860)
        self._profile = _profile()
        self.page = QWebEnginePage(self._profile, self)
        self.view = QWebEngineView()
        self.view.setPage(self.page)
        self.view.urlChanged.connect(self._url_changed)
        self.page.fullScreenRequested.connect(self._page_full_screen)
        self.view.titleChanged.connect(lambda title: self.setWindowTitle(f"{title} – SlowDreamer"))
        self._loop = [None, None]

        controls = QWidget()
        row = QHBoxLayout(controls)
        row.setContentsMargins(10, 4, 10, 6)
        home = QPushButton("Home")
        home.clicked.connect(lambda: self.view.setUrl(QUrl(HOME)))
        row.addWidget(home)
        previous = QPushButton("◀ Back")
        previous.setToolTip("The previous page")
        previous.clicked.connect(self.view.back)
        row.addWidget(previous)
        row.addSpacing(16)
        back = QPushButton("⟲ 5 seconds")
        back.setToolTip("Jump back 5 seconds")
        back.clicked.connect(lambda: self._js("{const v=__sd.video(); if(v) v.currentTime=Math.max(0,v.currentTime-5);}"))
        row.addWidget(back)
        row.addWidget(QLabel("Speed"))
        self.speed = ResetSlider(Qt.Orientation.Horizontal, reset_value=100, snap=5)
        self.speed.setRange(25, 175)
        self.speed.setValue(100)
        self.speed.setFixedWidth(220)
        self.speed.setToolTip("Drag in 5% steps • click the handle to return to 100%")
        self.speed.valueChanged.connect(self._speed_changed)
        row.addWidget(self.speed)
        self.speed_label = QLabel("100%")
        self.speed_label.setMinimumWidth(44)
        row.addWidget(self.speed_label)
        row.addSpacing(16)
        self.btn_a = QPushButton("Loop start (A)")
        self.btn_a.clicked.connect(lambda: self._mark(0))
        self.btn_b = QPushButton("Loop end (B)")
        self.btn_b.clicked.connect(lambda: self._mark(1))
        self.btn_clear = QPushButton("Clear loop")
        self.btn_clear.clicked.connect(self._clear_loop)
        for button in (self.btn_a, self.btn_b, self.btn_clear):
            row.addWidget(button)
        self.loop_label = QLabel("No loop")
        row.addWidget(self.loop_label)
        row.addSpacing(16)
        self.btn_full_picture = QPushButton("✕ Full picture")
        self.btn_full_picture.setToolTip("Left drag on the video zooms, right drag moves, the wheel zooms")
        self.btn_full_picture.clicked.connect(self._reset_zoom)
        row.addWidget(self.btn_full_picture)
        self.btn_full_screen = QPushButton("Full screen")
        self.btn_full_screen.setToolTip("Video fills the screen with these controls still showing. Esc returns.")
        self.btn_full_screen.clicked.connect(self._toggle_full_screen)
        row.addWidget(self.btn_full_screen)
        self.btn_timeline = QPushButton("Timeline")
        self.btn_timeline.setCheckable(True)
        self.btn_timeline.setToolTip("A strip for loops and section markers, like the main program's waveform")
        self.btn_timeline.toggled.connect(self._show_timeline)
        row.addWidget(self.btn_timeline)
        row.addStretch()

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.view, 1)
        layout.addWidget(controls)
        self.timeline = YouTubeTimeline(self)  # right under the controls, part of this window
        self.timeline.hide()
        layout.addWidget(self.timeline)
        self.setCentralWidget(central)
        self.view.setUrl(QUrl(HOME))

        self._reapply = QTimer(self)
        self._reapply.setInterval(1000)
        self._reapply.timeout.connect(self._push_settings)
        self._reapply.start()
        self._was_maximized = False
        QShortcut(QKeySequence("Escape"), self, activated=self._leave_full_screen)
        self._markers = []
        self._video_id = None
        self._timeline_length = 0.0
        wave = self.timeline.wave
        wave.seeked.connect(self._seek)
        wave.scrubbed.connect(self._seek)
        wave.playFromRequested.connect(self._seek)
        wave.loopDragged.connect(self._set_loop)
        wave.loopAdjusted.connect(self._set_loop)
        wave.sectionLoopRequested.connect(self._set_loop)
        wave.loopCleared.connect(self._clear_loop)
        wave.markerRequested.connect(self._add_marker)
        wave.markerMoved.connect(self._marker_moved)
        wave.markerMenuRequested.connect(self._marker_menu)
        self.timeline.btn_marker.clicked.connect(self._mark_section)
        self.timeline.btn_clear.clicked.connect(self._clear_loop)
        # Only when the strip has been clicked: S must still type in YouTube's search box.
        QShortcut(QKeySequence("S"), self.timeline, activated=self._mark_section, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._timeline_timer = QTimer(self)
        self._timeline_timer.setInterval(66)
        self._timeline_timer.timeout.connect(self._follow_video)
        self.btn_timeline.setChecked(True)  # on unless turned off

    def _toggle_full_screen(self):
        if self.isFullScreen():
            self._leave_full_screen()
        else:
            self._enter_full_screen()
            self._js("if (window.__sd) __sd.fill(true);")

    def _enter_full_screen(self):
        if not self.isFullScreen():
            self._was_maximized = self.isMaximized()
            self.showFullScreen()
            self.btn_full_screen.setText("Exit full screen")

    def _leave_full_screen(self):
        if self.isFullScreen():
            self.showMaximized() if self._was_maximized else self.showNormal()
            self.btn_full_screen.setText("Full screen")
        self._js("if (window.__sd) __sd.fill(false);")
        if self.page is not None:
            self.page.triggerAction(QWebEnginePage.WebAction.ExitFullScreen)

    def _page_full_screen(self, request):
        # YouTube's own full screen button: same result, controls still showing.
        request.accept()
        if request.toggleOn():
            self._enter_full_screen()
        elif self.isFullScreen():
            self.showMaximized() if self._was_maximized else self.showNormal()
            self.btn_full_screen.setText("Full screen")

    def _js(self, code, callback=None):
        if self.page is None:
            return
        if callback:
            self.page.runJavaScript(code, WORLD, callback)
        else:
            self.page.runJavaScript(code, WORLD)

    def _push_settings(self):
        rate = self.speed.value() / 100
        a, b = self._loop
        self._js(
            "if (window.__sd) {"
            f"__sd.rate = {rate if abs(rate - 1) > 1e-3 else 'null'};"
            f"__sd.a = {a if a is not None else 'null'}; __sd.b = {b if b is not None else 'null'};"
            "}"
        )

    def _reset_zoom(self):
        self._js("if (window.__sd) __sd.resetZoom();")

    def _url_changed(self, url):
        # A new video starts with no loop.
        if "watch" in url.path() or "shorts" in url.path():
            self._clear_loop()
            self._reset_zoom()
            self._video_id = QUrlQuery(url).queryItemValue("v") or url.path()
            self._markers = self._load_markers().get(self._video_id, [])
            self._timeline_length = 0.0
            self._refresh_markers()

    # ----- floating timeline ------------------------------------------------
    def _show_timeline(self, on):
        if on:
            self.timeline.show()
            self._timeline_timer.start()
        else:
            self._timeline_timer.stop()
            self.timeline.hide()

    def _follow_video(self):
        self._js("JSON.stringify(window.__sd ? __sd.state() : null)", self._video_state)

    def _video_state(self, raw):
        state = json.loads(raw) if raw else None
        if not state or not state.get("d"):
            return
        wave = self.timeline.wave
        if abs(state["d"] - self._timeline_length) > 0.5:
            self._timeline_length = float(state["d"])
            self.timeline.show_placeholder(self._timeline_length, self._video_id)
            self._refresh_markers()
            self._show_loop()
        self.timeline.add_levels(state.get("levels"))
        wave.set_position(float(state["t"]))

    def _seek(self, seconds):
        self._js(f"{{const v=__sd.video(); if(v) v.currentTime={float(seconds):.3f};}}")

    def _set_loop(self, start, end):
        self._loop = [float(start), float(end)]
        self._show_loop()
        self._push_settings()

    def _mark_section(self):
        """As in the main program: both ends of a loop first, then the current moment."""
        a, b = self._loop
        wave = self.timeline.wave
        ends = [a, b] if a is not None and b is not None else []
        times = ends if ends and not all(any(abs(m - t) < 1e-3 for m in self._markers) for t in ends) else [wave._position]
        for seconds in times:
            self._add_marker(seconds)

    def _add_marker(self, seconds):
        if not any(abs(m - seconds) < 1e-3 for m in self._markers):
            self._markers = sorted(self._markers + [float(seconds)])
            self._save_markers()
        self._refresh_markers()

    def _marker_moved(self, index, seconds):
        if 0 <= index < len(self._markers):
            self._markers[index] = float(seconds)
            self._markers.sort()
            self._save_markers()
        self._refresh_markers()

    def _marker_menu(self, index, position):
        menu = QMenu(self.timeline)
        remove = menu.addAction("Delete this marker")
        if menu.exec(position) is remove and 0 <= index < len(self._markers):
            del self._markers[index]
            self._save_markers()
            self._refresh_markers()

    def _refresh_markers(self):
        self.timeline.wave.set_markers([(seconds, "", SECTION_COLOR) for seconds in self._markers])

    @staticmethod
    def _markers_file():
        return app_data_dir() / "youtube_markers.json"

    def _load_markers(self):
        try:
            return json.loads(self._markers_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_markers(self):
        if not self._video_id:
            return
        everything = self._load_markers()
        everything[self._video_id] = self._markers
        try:
            self._markers_file().parent.mkdir(parents=True, exist_ok=True)
            self._markers_file().write_text(json.dumps(everything), encoding="utf-8")
        except OSError:
            pass

    def _speed_changed(self, value):
        self.speed_label.setText(f"{value}%")
        if value == 100:
            self._js("if (window.__sd) { __sd.rate = null; const v = __sd.video(); if (v) v.playbackRate = 1; }")
        self._push_settings()

    def _mark(self, index):
        def store(raw):
            state = json.loads(raw) if raw else None
            if not state:
                self.loop_label.setText("Start a video first")
                return
            self._loop[index] = float(state["t"])
            a, b = self._loop
            if a is not None and b is not None and b <= a:
                self._loop = [b, a] if index == 0 else [a, None]
            self._show_loop()
            self._push_settings()
        self._js("JSON.stringify(window.__sd ? __sd.state() : null)", store)

    def _clear_loop(self):
        self._loop = [None, None]
        self._show_loop()
        self._push_settings()

    def _show_loop(self):
        a, b = self._loop
        self.timeline.wave.set_loop(a, b) if a is not None and b is not None else self.timeline.wave.set_loop(None, None)
        if a is None and b is None:
            self.loop_label.setText("No loop")
        else:
            self.loop_label.setText(f"Loop {format_time(a) if a is not None else '…'} – {format_time(b) if b is not None else '…'}")

    def closeEvent(self, event):
        self._reapply.stop()
        self._timeline_timer.stop()
        # Qt requires pages to be deleted before the shared profile, which
        # lives until the app exits, so delete the page now.
        page, self.page = self.page, None
        if page is not None:
            self.view.setPage(QWebEnginePage(self.view))
            shiboken6.delete(page)
        super().closeEvent(event)
