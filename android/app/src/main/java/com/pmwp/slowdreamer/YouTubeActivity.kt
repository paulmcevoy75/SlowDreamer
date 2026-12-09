package com.pmwp.slowdreamer

import android.annotation.SuppressLint
import android.os.Bundle
import android.view.View
import android.view.ViewGroup
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import com.pmwp.slowdreamer.core.Blocks
import com.pmwp.slowdreamer.ui.Colors
import com.pmwp.slowdreamer.ui.ResetSlider
import com.pmwp.slowdreamer.ui.addWeighted
import com.pmwp.slowdreamer.ui.button
import com.pmwp.slowdreamer.ui.column
import com.pmwp.slowdreamer.ui.dpx
import com.pmwp.slowdreamer.ui.label
import com.pmwp.slowdreamer.ui.row
import com.pmwp.slowdreamer.ui.setButtonOn
import org.json.JSONObject
import java.util.Locale

private const val HOME = "https://m.youtube.com/"

/**
 * Keeps our speed and loop applied as YouTube swaps videos without reloading,
 * and adds zoom by touch: drag a box to zoom into it, pinch to zoom, two
 * fingers to move, a tap goes through to the player. Zoom resizes the video
 * element, as on Windows (a CSS transform turned the video black there).
 */
private const val CONTROLLER_JS = """
(function () {
  if (window.__sd) return;
  const sd = window.__sd = {rate: null, a: null, b: null, zoom: {s: 1, x: 0, y: 0}, history: []};
  sd.video = () => document.querySelector('video.html5-main-video') || document.querySelector('video');
  sd.state = () => { const v = sd.video(); return v ? {t: v.currentTime, d: v.duration || 0, rate: v.playbackRate} : null; };
  sd.host = v => v.closest('.html5-video-player') || v.closest('#player-container-id') || v.parentElement;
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
  }, 50);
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
      const host = sd.host(v);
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
  sd.resetZoom = () => { sd.history.push({...sd.zoom}); sd.zoom = {s: 1, x: 0, y: 0}; sd.applyZoom(); };
  sd.undoZoom = () => { if (sd.history.length) { sd.zoom = sd.history.pop(); sd.applyZoom(); } };
  sd.zoomed = () => sd.zoom.s > 1.001;
  sd.fill = on => {
    const v = sd.video();
    if (!v) return;
    const host = sd.host(v);
    if (on && !sd.filled) {
      sd.filled = {host: host, css: host.style.cssText, overflow: document.documentElement.style.overflow};
      const style = sd.filled.style = document.createElement('style');
      style.textContent = 'body * {visibility: hidden !important;} .sd-fill, .sd-fill * {visibility: visible !important;}'
        + ' html, body {background: #000 !important;}';
      host.classList.add('sd-fill');
      document.head.appendChild(style);
      host.style.cssText += ';position:fixed !important;left:0 !important;top:0 !important;'
        + 'width:100vw !important;height:100vh !important;z-index:2147483000 !important;';
      document.documentElement.style.overflow = 'hidden';
    } else if (!on && sd.filled) {
      sd.filled.host.style.cssText = sd.filled.css;
      sd.filled.host.classList.remove('sd-fill');
      sd.filled.style.remove();
      document.documentElement.style.overflow = sd.filled.overflow;
      sd.filled = null;
    }
    window.dispatchEvent(new Event('resize'));
  };
  sd.overlay = () => {
    const v = sd.video();
    if (!v) return null;
    const host = sd.host(v);
    let o = host.querySelector(':scope > .sd-zoom');
    if (o) return o;
    if (getComputedStyle(host).position === 'static') host.style.position = 'relative';
    o = document.createElement('div');
    o.className = 'sd-zoom';
    // Leave the bottom strip free for the player's own controls.
    o.style.cssText = 'position:absolute;left:0;right:0;top:0;bottom:56px;z-index:99;touch-action:none;';
    const mark = document.createElement('div');
    mark.style.cssText = 'position:absolute;border:2px dashed #fc0;display:none;pointer-events:none;';
    o.appendChild(mark);
    let drag = null, pinch = null;
    const point = t => ({x: t.clientX, y: t.clientY});
    o.addEventListener('touchstart', e => {
      e.preventDefault(); e.stopPropagation();
      const box = host.getBoundingClientRect();
      if (e.touches.length >= 2) {
        drag = null; mark.style.display = 'none';
        const a = point(e.touches[0]), b = point(e.touches[1]);
        pinch = {d: Math.hypot(a.x - b.x, a.y - b.y), cx: (a.x + b.x) / 2, cy: (a.y + b.y) / 2, start: {...sd.zoom}, box: box};
        sd.history.push({...sd.zoom});
      } else {
        const p = point(e.touches[0]);
        drag = {x: p.x, y: p.y, ex: p.x, ey: p.y, moved: false};
      }
    }, {passive: false});
    o.addEventListener('touchmove', e => {
      e.preventDefault(); e.stopPropagation();
      const box = host.getBoundingClientRect();
      if (pinch && e.touches.length >= 2) {
        const a = point(e.touches[0]), b = point(e.touches[1]);
        const d = Math.hypot(a.x - b.x, a.y - b.y), cx = (a.x + b.x) / 2, cy = (a.y + b.y) / 2;
        const s = Math.max(1, Math.min(16, pinch.start.s * d / pinch.d));
        const fx = (pinch.cx - box.left) / box.width, fy = (pinch.cy - box.top) / box.height;
        sd.zoom.s = s;
        sd.zoom.x = fx - (fx - pinch.start.x) * s / pinch.start.s + (cx - pinch.cx) / box.width;
        sd.zoom.y = fy - (fy - pinch.start.y) * s / pinch.start.s + (cy - pinch.cy) / box.height;
        if (s <= 1) { sd.zoom.x = 0; sd.zoom.y = 0; }
        sd.clamp(); sd.applyZoom();
      } else if (drag) {
        const p = point(e.touches[0]);
        drag.ex = p.x; drag.ey = p.y;
        if (Math.abs(p.x - drag.x) + Math.abs(p.y - drag.y) > 10) drag.moved = true;
        if (drag.moved) {
          mark.style.display = 'block';
          mark.style.left = (Math.min(p.x, drag.x) - box.left) + 'px';
          mark.style.top = (Math.min(p.y, drag.y) - box.top) + 'px';
          mark.style.width = Math.abs(p.x - drag.x) + 'px';
          mark.style.height = Math.abs(p.y - drag.y) + 'px';
        }
      }
    }, {passive: false});
    o.addEventListener('touchend', e => {
      e.preventDefault(); e.stopPropagation();
      if (e.touches.length) return;
      if (pinch) { pinch = null; return; }
      const start = drag;
      drag = null;
      mark.style.display = 'none';
      if (!start) return;
      if (!start.moved) {
        // A plain tap reaches whatever is underneath, such as Skip Ad or the player's controls.
        o.style.pointerEvents = 'none';
        const under = document.elementFromPoint(start.x, start.y);
        o.style.pointerEvents = '';
        if (under) under.click();
        return;
      }
      const box = host.getBoundingClientRect();
      const width = Math.abs(start.ex - start.x), height = Math.abs(start.ey - start.y);
      if (width < 24 || height < 24) return;
      sd.history.push({...sd.zoom});
      const u = ((Math.min(start.ex, start.x) - box.left) / box.width - sd.zoom.x) / sd.zoom.s;
      const w = ((Math.min(start.ey, start.y) - box.top) / box.height - sd.zoom.y) / sd.zoom.s;
      // Keep the picture proportions: use the larger side of the box.
      const fraction = Math.max(width / box.width, height / box.height) / sd.zoom.s;
      sd.zoom.s = Math.min(16, 1 / fraction);
      sd.zoom.x = -u * sd.zoom.s;
      sd.zoom.y = -w * sd.zoom.s;
      sd.clamp(); sd.applyZoom();
    }, {passive: false});
    host.appendChild(o);
    return o;
  };
})();
"""

/** YouTube in its own player, with practice controls: speed, loop, zoom and full screen. No downloading. */
class YouTubeActivity : AppCompatActivity() {
    private lateinit var web: WebView
    private lateinit var controls: View
    private lateinit var speedLabel: TextView
    private lateinit var loopA: Button
    private lateinit var loopB: Button
    private lateinit var fullButton: Button
    private var speed = 100
    private var full = false
    private var a: Double? = null
    private var b: Double? = null

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val prefs = getSharedPreferences("slowdreamer", MODE_PRIVATE)
        if (Blocks(this, prefs).until(Blocks.YOUTUBE) != null) {
            Toast.makeText(this, "You blocked YouTube for now.", Toast.LENGTH_LONG).show()
            finish()
            return
        }
        web = WebView(this).apply {
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.mediaPlaybackRequiresUserGesture = false
            webChromeClient = WebChromeClient()
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                    val host = request.url.host.orEmpty()
                    // Stay on YouTube; other links are not followed.
                    return !(host.endsWith("youtube.com") || host.endsWith("google.com") || host.endsWith("youtu.be"))
                }

                override fun onPageFinished(view: WebView, url: String) {
                    inject()
                    pushSettings()
                }
            }
        }
        if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
            WebViewCompat.addDocumentStartJavaScript(web, CONTROLLER_JS, setOf("https://m.youtube.com", "https://www.youtube.com"))
        }

        speedLabel = label("100%", 14f).apply { minWidth = dpx(56); gravity = android.view.Gravity.CENTER }
        val slider = ResetSlider(this, 36, 18, onReset = { setSpeed(100) }, onMove = { setSpeed(10 + it * 5) })
        this.slider = slider
        loopA = button("Loop start (A)") { mark(true) }
        loopB = button("Loop end (B)") { mark(false) }
        fullButton = button("Full screen") { setFull(!full) }
        val buttons = row(
            button("Home") { web.loadUrl(HOME) },
            button("◀ Back") { if (web.canGoBack()) web.goBack() },
            button("⟲ 5 s") { js("(function(){const v=__sd.video(); if (v) v.currentTime = Math.max(0, v.currentTime - 5);})()") },
            loopA, loopB,
            button("Clear loop") { clearLoop() },
            button("↶ Zoom") { js("__sd.undoZoom()") },
            button("✕ Full picture") { js("__sd.resetZoom()") },
            fullButton,
        )
        for (i in 0 until buttons.childCount) (buttons.getChildAt(i).layoutParams as? LinearLayout.LayoutParams)?.setMargins(dpx(2), dpx(2), dpx(2), dpx(2))
        controls = column().apply {
            setBackgroundColor(Colors.BACKGROUND)
            addView(row().apply {
                addView(label("Speed", 13f).apply { setPadding(dpx(6), 0, dpx(4), 0) })
                addWeighted(slider)
                addView(button("−") { setSpeed(speed - 1) }, LinearLayout.LayoutParams(dpx(44), dpx(44)))
                addView(speedLabel)
                addView(button("+") { setSpeed(speed + 1) }, LinearLayout.LayoutParams(dpx(44), dpx(44)))
            })
            addView(HorizontalScrollView(this@YouTubeActivity).apply {
                isHorizontalScrollBarEnabled = false
                addView(buttons)
            })
        }
        setContentView(FrameLayout(this).apply {
            fitsSystemWindows = true
            setBackgroundColor(Colors.BACKGROUND)
            addView(column().apply {
                addWeighted(web)
                addView(controls)
            }, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        })
        onBackPressedDispatcher.addCallback(this, object : androidx.activity.OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                when {
                    full -> setFull(false)
                    web.canGoBack() -> web.goBack()
                    else -> finish()
                }
            }
        })
        web.loadUrl(intent.getStringExtra("url") ?: HOME)
    }

    private lateinit var slider: ResetSlider

    private fun js(code: String, result: ((String) -> Unit)? = null) {
        web.evaluateJavascript("(function(){ if (!window.__sd) return null; return ($code); })()") { result?.invoke(it) }
    }

    private fun inject() = web.evaluateJavascript(CONTROLLER_JS, null)

    private fun pushSettings() {
        val rate = if (speed == 100) "null" else String.format(Locale.US, "%.2f", speed / 100.0)
        js("(function(){ __sd.rate = $rate; __sd.a = ${a ?: "null"}; __sd.b = ${b ?: "null"}; if (__sd.rate === null) { const v = __sd.video(); if (v) v.playbackRate = 1; } })()")
    }

    private fun setSpeed(value: Int) {
        speed = value.coerceIn(10, 190)
        slider.progress = (speed - 10) / 5
        speedLabel.text = "$speed%"
        pushSettings()
    }

    private fun mark(start: Boolean) {
        js("JSON.stringify(__sd.state())") { raw ->
            val text = raw.trim('"').replace("\\\"", "\"")
            val state = runCatching { JSONObject(text) }.getOrNull()
            if (state == null) {
                Toast.makeText(this, "Start a video first.", Toast.LENGTH_SHORT).show()
                return@js
            }
            val time = state.getDouble("t")
            if (start) a = time else b = time
            if (a != null && b != null && b!! <= a!!) {
                if (start) b = null else a = null
            }
            showLoop()
            pushSettings()
        }
    }

    private fun clearLoop() {
        a = null
        b = null
        showLoop()
        pushSettings()
    }

    private fun showLoop() {
        loopA.text = a?.let { "A ${clock(it)}" } ?: "Loop start (A)"
        loopB.text = b?.let { "B ${clock(it)}" } ?: "Loop end (B)"
        loopA.setButtonOn(a != null)
        loopB.setButtonOn(b != null)
    }

    private fun clock(seconds: Double) = String.format(Locale.US, "%d:%04.1f", seconds.toInt() / 60, seconds % 60)

    /** Full screen: the player fills the screen, leaving our controls showing. */
    private fun setFull(on: Boolean) {
        full = on
        fullButton.text = if (on) "Leave full screen" else "Full screen"
        val bars = WindowCompat.getInsetsController(window, window.decorView)
        if (on) {
            bars.hide(WindowInsetsCompat.Type.systemBars())
            bars.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        } else {
            bars.show(WindowInsetsCompat.Type.systemBars())
        }
        js("__sd.fill(${if (on) "true" else "false"})")
    }

    override fun onPause() {
        super.onPause()
        if (::web.isInitialized) web.onPause()
    }

    override fun onResume() {
        super.onResume()
        if (::web.isInitialized) web.onResume()
    }

    override fun onDestroy() {
        if (::web.isInitialized) web.destroy()
        super.onDestroy()
    }
}
