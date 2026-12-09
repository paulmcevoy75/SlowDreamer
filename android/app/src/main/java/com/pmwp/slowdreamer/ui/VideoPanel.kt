package com.pmwp.slowdreamer.ui

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.RenderEffect
import android.graphics.RuntimeShader
import android.net.Uri
import android.os.Build
import android.view.Gravity
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import android.view.TextureView
import android.view.View
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.PlaybackParameters
import androidx.media3.common.Player
import androidx.media3.common.VideoSize
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.SeekParameters
import kotlin.math.abs

private const val SHARPEN = """
uniform shader image;
uniform float2 step;
half4 main(float2 p) {
    half3 c = image.eval(p).rgb;
    half3 n = image.eval(p + float2(0, -step.y)).rgb + image.eval(p + float2(0, step.y)).rgb
            + image.eval(p + float2(-step.x, 0)).rgb + image.eval(p + float2(step.x, 0)).rgb;
    return half4(clamp(c * 2.0 - n * 0.25, 0.0, 1.0), 1.0);
}
"""

/**
 * Shows the video, silent and following the audio engine's clock. One finger
 * draws a zoom area of any shape; two fingers pinch and move. Back, forward and
 * X step through zooms and leave them.
 */
@SuppressLint("ViewConstructor", "ClickableViewAccessibility")
class VideoPanel(context: Context, private val onError: (String) -> Unit, private val onCrop: (RectF?) -> Unit) : FrameLayout(context) {
    private val texture = TextureView(context)
    private val cover = ImageView(context).apply { scaleType = ImageView.ScaleType.FIT_CENTER; visibility = GONE }
    private val overlay = Overlay(context)
    private val zoomBar = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; visibility = GONE }
    private var player: ExoPlayer? = null

    private var videoWidth = 16
    private var videoHeight = 9
    private var crop: RectF? = null
    private val past = ArrayList<RectF?>()
    private val future = ArrayList<RectF?>()
    private var sharpen = false
    private var lastSeekAt = 0L

    val hasVideo get() = player != null

    init {
        setBackgroundColor(Color.BLACK)
        addView(texture, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        addView(cover, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        addView(overlay, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        zoomBar.addView(context.button("↶") { undo() })
        zoomBar.addView(context.button("↷") { redo() })
        zoomBar.addView(context.button("✕") { setCropWithHistory(null) })
        addView(zoomBar, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT, Gravity.TOP or Gravity.END))
        addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ -> applyTransform() }
    }

    fun open(uri: Uri) {
        close()
        cover.visibility = GONE
        texture.visibility = VISIBLE
        val created = ExoPlayer.Builder(context).build()
        // The sound comes from the audio engine; turning it off here frees the player to follow any speed.
        created.trackSelectionParameters = created.trackSelectionParameters.buildUpon()
            .setTrackTypeDisabled(C.TRACK_TYPE_AUDIO, true)
            .build()
        created.setVideoTextureView(texture)
        created.addListener(object : Player.Listener {
            override fun onVideoSizeChanged(size: VideoSize) {
                if (size.width > 0 && size.height > 0) {
                    videoWidth = (size.width * size.pixelWidthHeightRatio).toInt()
                    videoHeight = size.height
                    applyTransform()
                }
            }

            override fun onPlayerError(error: PlaybackException) {
                onError("This phone can't show this video. The sound will still play.")
            }
        })
        created.setMediaItem(MediaItem.fromUri(uri))
        created.prepare()
        player = created
    }

    fun showCover(image: android.graphics.Bitmap) {
        close()
        texture.visibility = GONE
        cover.setImageBitmap(image)
        cover.visibility = VISIBLE
    }

    fun close() {
        player?.release()
        player = null
        crop = null
        past.clear()
        future.clear()
        refreshBar()
    }

    /** Called often while playing: keeps the picture on the audio's time. */
    fun follow(seconds: Double, speed: Double, playing: Boolean) {
        val video = player ?: return
        if (video.playbackParameters.speed != speed.toFloat()) video.playbackParameters = PlaybackParameters(speed.toFloat())
        if (video.playWhenReady != playing) video.playWhenReady = playing
        val target = (seconds * 1000).toLong()
        val now = System.currentTimeMillis()
        if (abs(video.currentPosition - target) > 200 && now - lastSeekAt > 400 && playing) {
            lastSeekAt = now
            video.setSeekParameters(SeekParameters.EXACT)
            video.seekTo(target)
        }
    }

    /** Move straight to a time. While a finger is dragging, nearby key frames keep it smooth. */
    fun seek(seconds: Double, exact: Boolean) {
        val video = player ?: return
        video.setSeekParameters(if (exact) SeekParameters.EXACT else SeekParameters.CLOSEST_SYNC)
        video.seekTo((seconds * 1000).toLong())
    }

    fun setSharpen(enabled: Boolean) {
        sharpen = enabled
        applySharpen()
    }

    private fun applySharpen() {
        if (Build.VERSION.SDK_INT < 33) return
        texture.setRenderEffect(
            if (sharpen) {
                val shader = RuntimeShader(SHARPEN)
                shader.setFloatUniform("step", 1f, 1f)
                RenderEffect.createRuntimeShaderEffect(shader, "image")
            } else {
                null
            },
        )
    }

    val canSharpen get() = Build.VERSION.SDK_INT >= 33

    fun restoreCrop(region: List<Double>?) {
        crop = region?.takeIf { it.size == 4 }?.let {
            RectF(it[0].toFloat(), it[1].toFloat(), (it[0] + it[2]).toFloat(), (it[1] + it[3]).toFloat())
        }
        applyTransform()
        refreshBar()
    }

    private fun setCropWithHistory(region: RectF?) {
        past.add(crop)
        future.clear()
        crop = region
        changed()
    }

    private fun undo() {
        if (past.isEmpty()) return
        future.add(crop)
        crop = past.removeAt(past.size - 1)
        changed()
    }

    private fun redo() {
        if (future.isEmpty()) return
        past.add(crop)
        crop = future.removeAt(future.size - 1)
        changed()
    }

    private fun changed() {
        applyTransform()
        refreshBar()
        onCrop(crop)
    }

    private fun refreshBar() {
        zoomBar.visibility = if (crop != null || past.isNotEmpty()) VISIBLE else GONE
    }

    private fun matrixFor(region: RectF?): Matrix {
        val area = region ?: RectF(0f, 0f, 1f, 1f)
        val w = width.toFloat().coerceAtLeast(1f)
        val h = height.toFloat().coerceAtLeast(1f)
        val fit = minOf(w / (area.width() * videoWidth), h / (area.height() * videoHeight))
        val sx = fit * videoWidth / w
        val sy = fit * videoHeight / h
        return Matrix().apply {
            setScale(sx, sy)
            postTranslate(w / 2 - area.centerX() * w * sx, h / 2 - area.centerY() * h * sy)
        }
    }

    private fun applyTransform() {
        texture.setTransform(matrixFor(crop))
        texture.invalidate()
    }

    /** Turns a point on the screen into a place on the video, from 0 to 1. */
    private fun toVideo(x: Float, y: Float): Pair<Float, Float> {
        val inverse = Matrix()
        matrixFor(crop).invert(inverse)
        val point = floatArrayOf(x, y)
        inverse.mapPoints(point)
        return (point[0] / width).coerceIn(0f, 1f) to (point[1] / height).coerceIn(0f, 1f)
    }

    private inner class Overlay(context: Context) : View(context) {
        private var down = false
        private var startX = 0f
        private var startY = 0f
        private var endX = 0f
        private var endY = 0f
        private var pinching = false
        private var pinchStart: RectF? = null
        private var lastFocusX = 0f
        private var lastFocusY = 0f
        private val paint = Paint().apply {
            style = Paint.Style.STROKE
            color = Colors.LOOP
            strokeWidth = 2 * resources.displayMetrics.density
        }
        private val scale = ScaleGestureDetector(context, object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
            override fun onScaleBegin(detector: ScaleGestureDetector): Boolean {
                pinching = true
                down = false
                pinchStart = crop
                lastFocusX = detector.focusX
                lastFocusY = detector.focusY
                return true
            }

            override fun onScale(detector: ScaleGestureDetector): Boolean {
                val area = RectF(crop ?: RectF(0f, 0f, 1f, 1f))
                val factor = 1f / detector.scaleFactor
                val newWidth = (area.width() * factor).coerceIn(0.02f, 1f)
                val newHeight = (area.height() * factor).coerceIn(0.02f, 1f)
                val moveX = (lastFocusX - detector.focusX) / width * area.width()
                val moveY = (lastFocusY - detector.focusY) / height * area.height()
                lastFocusX = detector.focusX
                lastFocusY = detector.focusY
                val left = (area.centerX() + moveX - newWidth / 2).coerceIn(0f, 1f - newWidth)
                val top = (area.centerY() + moveY - newHeight / 2).coerceIn(0f, 1f - newHeight)
                crop = RectF(left, top, left + newWidth, top + newHeight)
                applyTransform()
                return true
            }

            override fun onScaleEnd(detector: ScaleGestureDetector) {
                past.add(pinchStart)
                future.clear()
                changed()
            }
        })

        override fun onTouchEvent(event: MotionEvent): Boolean {
            if (!hasVideo) return false
            parent?.requestDisallowInterceptTouchEvent(true)
            scale.onTouchEvent(event)
            if (event.pointerCount > 1 || scale.isInProgress) return true
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    pinching = false
                    down = true
                    startX = event.x
                    startY = event.y
                    endX = event.x
                    endY = event.y
                }
                MotionEvent.ACTION_MOVE -> if (down) {
                    endX = event.x
                    endY = event.y
                    invalidate()
                }
                MotionEvent.ACTION_UP -> {
                    if (down) finishSelection()
                    down = false
                    invalidate()
                }
                MotionEvent.ACTION_CANCEL -> {
                    down = false
                    invalidate()
                }
            }
            return true
        }

        private fun finishSelection() {
            val minimum = 24 * resources.displayMetrics.density
            if (abs(endX - startX) < minimum || abs(endY - startY) < minimum) return
            val (x1, y1) = toVideo(startX, startY)
            val (x2, y2) = toVideo(endX, endY)
            if (abs(x2 - x1) < 0.01f || abs(y2 - y1) < 0.01f) return
            setCropWithHistory(RectF(minOf(x1, x2), minOf(y1, y2), maxOf(x1, x2), maxOf(y1, y2)))
        }

        override fun onDraw(canvas: Canvas) {
            if (down) canvas.drawRect(minOf(startX, endX), minOf(startY, endY), maxOf(startX, endX), maxOf(startY, endY), paint)
        }
    }
}
