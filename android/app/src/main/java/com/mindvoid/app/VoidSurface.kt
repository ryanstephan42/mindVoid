package com.mindvoid.app

import android.graphics.Paint
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculateCentroid
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.Alignment
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.TransformOrigin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.withTransform
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChange
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.onLongClick
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import kotlin.math.PI
import kotlin.math.min
import kotlin.math.sin
import kotlin.random.Random

data class SavedDrawing(
    val type: String, val position: ThoughtPosition, val width: Float, val height: Float,
    val color: Color, val stroke: Float, val text: String, val points: List<ThoughtPosition>
)

data class SavedMap(val links: List<Pair<Long, Long>>, val drawings: List<SavedDrawing>, val warning: String?)

fun readSavedMap(json: String?): SavedMap {
    if (json == null) return SavedMap(emptyList(), emptyList(), null)
    val map = JSONObject(json)
    val links = map.getJSONArray("links")
    val pairs = (0 until links.length()).map {
        links.getJSONObject(it).let { link -> link.getLong("source_id") to link.getLong("target_id") }
    }
    val drawings = mutableListOf<SavedDrawing>()
    var warning: String? = null
    val raw = map.getJSONArray("drawings")
    for (index in 0 until raw.length()) {
        try {
            val drawing = raw.getJSONObject(index)
            val type = drawing.getString("type")
            require(type in listOf("rectangle", "circle", "triangle", "line", "arrow", "text", "freehand"))
            val points = if (type != "freehand" || drawing.isNull("points")) JSONArray()
                else JSONArray(drawing.getString("points"))
            val parsedPoints = (0 until points.length()).map { pointIndex ->
                val point = points.optJSONObject(pointIndex)
                if (point != null) ThoughtPosition(point.getDouble("x"), point.getDouble("y"))
                else points.getJSONArray(pointIndex).let { ThoughtPosition(it.getDouble(0), it.getDouble(1)) }
            }
            val width = drawing.optDouble("width", 100.0).toFloat()
            val height = drawing.optDouble("height", 100.0).toFloat()
            val stroke = drawing.optDouble("stroke_width", 2.0).toFloat()
            require(width.isFinite() && height.isFinite() && stroke.isFinite() &&
                width >= 0 && height >= 0 && stroke >= 0)
            drawings.add(SavedDrawing(
                type, ThoughtPosition(drawing.optDouble("x", 0.0), drawing.optDouble("y", 0.0)),
                width, height,
                Color(android.graphics.Color.parseColor(drawing.optString("color", "#64748b"))),
                stroke,
                if (drawing.isNull("text")) "" else drawing.optString("text"), parsedPoints
            ))
        } catch (_: JSONException) {
            warning = "Some saved drawings have unsupported data. They remain preserved on your server."
        } catch (_: IllegalArgumentException) {
            warning = "Some saved drawings cannot be shown. They remain preserved on your server."
        }
    }
    return SavedMap(pairs, drawings, warning)
}

fun fitVoid(items: List<InboxItem>, sizes: Map<String, Size>, size: Size, density: Float): VoidCamera {
    if (items.isEmpty() || size.width <= 0 || size.height <= 0) return VoidCamera()
    val left = items.minOf { it.position.x }
    val top = items.minOf { it.position.y }
    val right = items.maxOf { it.position.x + (sizes[it.id]?.width ?: 260f) }
    val bottom = items.maxOf { it.position.y + (sizes[it.id]?.height ?: 90f) }
    val width = (right - left).coerceAtLeast(100.0)
    val height = (bottom - top).coerceAtLeast(50.0)
    val zoom = min((size.width / density - 64) / width, (size.height / density - 160) / height)
        .coerceIn(0.12, 1.0).toFloat()
    return VoidCamera(ThoughtPosition((left + right) / 2, (top + bottom) / 2), zoom)
}

@Composable
fun VoidSurface(
    items: List<InboxItem>, map: SavedMap, camera: VoidCamera, size: Size,
    nodeSizes: MutableMap<String, Size>, focusedId: String?, modifier: Modifier = Modifier,
    onCamera: (VoidCamera) -> Unit, onCameraSaved: (VoidCamera) -> Unit,
    onEdit: (InboxItem) -> Unit, onMove: (InboxItem, ThoughtPosition) -> Unit, onSpaceTap: () -> Unit,
    actionMarks: Map<String, ThoughtActionMark>, onAction: (InboxItem) -> Unit, onForce: (InboxItem) -> Unit
) {
    val density = LocalDensity.current.density
    val ordered = remember(items, focusedId) {
        items.sortedBy { if (it.id == focusedId) 2 else if (it.base?.optBoolean("is_group") == true) 0 else 1 }
    }
    val bounds = remember { mutableMapOf<String, Rect>() }
    val actionBounds = remember { mutableMapOf<String, Rect>() }
    var preview by remember { mutableStateOf<Pair<String, ThoughtPosition>?>(null) }
    val currentItems by rememberUpdatedState(ordered)
    val currentCamera by rememberUpdatedState(camera)
    val currentSize by rememberUpdatedState(size)
    val edit by rememberUpdatedState(onEdit)
    val move by rememberUpdatedState(onMove)
    val cameraChanged by rememberUpdatedState(onCamera)
    val cameraSaved by rememberUpdatedState(onCameraSaved)
    val spaceTap by rememberUpdatedState(onSpaceTap)
    val actionTap by rememberUpdatedState(onAction)
    val force by rememberUpdatedState(onForce)
    val transition = rememberInfiniteTransition(label = "floating-void")
    val phase by transition.animateFloat(0f, (2 * PI).toFloat(),
        infiniteRepeatable(tween(5000, easing = LinearEasing)), label = "thought-drift")
    fun displayPosition(item: InboxItem): ThoughtPosition {
        val point = preview?.takeIf { it.first == item.id }?.second ?: item.position
        val drift = sin(phase + (item.id.hashCode() and 255) / 255f * (2 * PI).toFloat()) * 4 - 4
        return ThoughtPosition(point.x, point.y + drift)
    }
    Box(modifier.clipToBounds().pointerInput(density) {
        awaitEachGesture {
            val down = awaitFirstDown()
            val thought = currentItems.lastOrNull { bounds[it.id]?.contains(down.position) == true }
            val badge = thought?.takeIf { actionBounds[it.id]?.contains(down.position) == true }
            val movable = thought?.takeIf { badge == null && it.base?.optBoolean("is_locked") != true }
            var active = movable
            var view = currentCamera
            var accumulated = Offset.Zero
            var dragged = false
            var transformed = false
            var longPressed = false
            var elapsed = 0L
            var point = movable?.position
            try {
                while (true) {
                    val event = if (thought != null && badge == null && !dragged && !transformed && !longPressed) {
                        val remaining = viewConfiguration.longPressTimeoutMillis - elapsed
                        withTimeoutOrNull(remaining.coerceAtLeast(1)) { awaitPointerEvent() }
                    } else awaitPointerEvent()
                    if (event == null) {
                        longPressed = true; active = null; preview = null
                        force(thought!!)
                        continue
                    }
                    val pressed = event.changes.count { it.pressed }
                    event.changes.firstOrNull { it.id == down.id }?.let {
                        elapsed = it.uptimeMillis - down.uptimeMillis
                    }
                    if (longPressed) {
                        event.changes.forEach { it.consume() }
                    } else if (pressed >= 2) {
                        transformed = true; active = null; preview = null
                        view = view.transform(event.calculatePan(), event.calculateZoom(),
                            event.calculateCentroid(useCurrent = false), currentSize, density)
                        cameraChanged(view)
                        event.changes.forEach { it.consume() }
                    } else if (transformed) {
                        event.changes.forEach { it.consume() }
                    } else {
                        val change = event.changes.firstOrNull { it.id == down.id }
                        if (change != null) {
                            val delta = change.positionChange()
                            accumulated += delta
                            val starting = !dragged && accumulated.getDistance() > viewConfiguration.touchSlop
                            if (starting || dragged) {
                                dragged = true
                                val movement = if (starting) accumulated else delta
                                if (badge != null) {
                                    change.consume()
                                } else if (active != null && point != null) {
                                    point = ThoughtPosition(point!!.x + movement.x / (density * view.zoom),
                                        point!!.y + movement.y / (density * view.zoom))
                                    preview = active!!.id to point!!
                                } else {
                                    view = view.transform(movement, 1f, change.previousPosition, currentSize, density)
                                    cameraChanged(view)
                                }
                                change.consume()
                            }
                        }
                    }
                    if (event.changes.none { it.pressed }) break
                }
                if (dragged && active != null && point != null) move(active!!, point!!)
                else if (!dragged && !transformed && !longPressed) {
                    if (badge != null) actionTap(badge)
                    else if (thought != null) edit(thought) else spaceTap()
                }
                if ((dragged && badge == null) || transformed) cameraSaved(view)
            } finally { preview = null }
        }
    }) {
        val stars = remember { Random(42).let { random -> List(90) {
            Triple(random.nextFloat(), random.nextFloat(), random.nextFloat())
        } } }
        Canvas(Modifier.matchParentSize()) {
            drawRect(Brush.radialGradient(listOf(Color(0xFF1B2735), Color(0xFF090A0F)),
                center = Offset(this.size.width / 2, this.size.height), radius = this.size.height.coerceAtLeast(1f)))
            for ((x, y, light) in stars) {
                drawCircle(Color.White.copy(alpha = .07f + light * .22f),
                    radius = (.45f + light * .7f) * density,
                    center = Offset(x * this.size.width, y * this.size.height))
            }
            val canvasSize = this.size
            withTransform({
                translate((canvasSize.width / 2 - camera.center.x * density * camera.zoom).toFloat(),
                    (canvasSize.height / 2 - camera.center.y * density * camera.zoom).toFloat())
                scale(camera.zoom, camera.zoom, pivot = Offset.Zero)
            }) {
                map.drawings.forEach { drawSavedDrawing(it, density) }
                val byServerId = ordered.filter { it.serverId != null }.associateBy { it.serverId!! }
                for ((source, target) in map.links) {
                    val first = byServerId[source] ?: continue
                    val second = byServerId[target] ?: continue
                    fun center(item: InboxItem): Offset {
                        val position = displayPosition(item)
                        val dimensions = nodeSizes[item.id] ?: Size(180f, 50f)
                        return Offset(((position.x + dimensions.width / 2) * density).toFloat(),
                            ((position.y + dimensions.height / 2) * density).toFloat())
                    }
                    drawLine(Color(0xFF64748B).copy(alpha = .55f), center(first), center(second), 2.5f * density)
                }
            }
        }
        Layout(content = {
            ordered.forEach { item ->
                androidx.compose.runtime.key(item.id) {
                    val shape = RoundedCornerShape(20.dp)
                    val action = item.local.optBoolean("needs_action")
                    val outline = when {
                        item.conflict != null -> Color(0xFFFBBF24)
                        action -> Color(0xFFEF4444)
                        item.id == focusedId -> Color(0xFF60A5FA)
                        else -> Color(0xFFDDDDDD)
                    }
                    val title = if (item.local.isNull("title")) "" else item.local.optString("title")
                    val label = (if (title.isEmpty()) "" else "$title: ") + item.local.getString("content")
                    val mark = actionMarks[item.id]
                    Box(Modifier
                            .shadow(if (action) 16.dp else 4.dp, shape,
                                ambientColor = if (action) Color.Red else Color.Black,
                                spotColor = if (action) Color.Red else Color.Black)
                            .background(Color(0xFFFCFCFC), shape)
                            .border(if (action || item.conflict != null || item.id == focusedId) 2.dp else 1.dp, outline, shape)
                            .defaultMinSize(minWidth = 100.dp)
                            .heightIn(min = if (mark == null) 0.dp else 44.dp)
                            .semantics {
                                onClick("Open thought") { edit(item); true }
                                onLongClick("Force action") { force(item); true }
                            }) {
                        Text(label, color = Color(0xFF333333), fontSize = 14.sp,
                            textAlign = TextAlign.Center, maxLines = 8, overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.align(Alignment.Center)
                                .padding(start = 20.dp, end = if (mark == null) 20.dp else 64.dp,
                                    top = 10.dp, bottom = 10.dp))
                        if (mark != null) ThoughtActionGlyph(mark,
                            Modifier.align(Alignment.CenterEnd).size(44.dp).semantics {
                                contentDescription = mark.label
                                onClick(mark.label) { actionTap(item); true }
                            }.padding(10.dp))
                    }
                }
            }
        }, modifier = Modifier.matchParentSize()) { measurables, constraints ->
            val children = measurables.map { it.measure(Constraints(maxWidth = (300 * density).toInt())) }
            layout(constraints.maxWidth, constraints.maxHeight) {
                bounds.clear()
                actionBounds.clear()
                children.forEachIndexed { index, child ->
                    val item = ordered[index]
                    nodeSizes[item.id] = Size(child.width / density, child.height / density)
                    val origin = camera.screen(displayPosition(item), Size(constraints.maxWidth.toFloat(),
                        constraints.maxHeight.toFloat()), density)
                    bounds[item.id] = Rect(origin, Size(child.width * camera.zoom, child.height * camera.zoom))
                    if (actionMarks[item.id] != null) {
                        val badgeSize = 44 * density
                        actionBounds[item.id] = Rect(
                            Offset(origin.x + (child.width - badgeSize) * camera.zoom,
                                origin.y + (child.height - badgeSize) / 2 * camera.zoom),
                            Size(badgeSize * camera.zoom, badgeSize * camera.zoom))
                    }
                    child.placeWithLayer(origin.x.coerceIn(-1000000f, 1000000f).toInt(),
                        origin.y.coerceIn(-1000000f, 1000000f).toInt()) {
                        scaleX = camera.zoom; scaleY = camera.zoom
                        transformOrigin = TransformOrigin(0f, 0f)
                    }
                }
            }
        }
    }
}

private fun DrawScope.drawSavedDrawing(drawing: SavedDrawing, density: Float) {
    val x = drawing.position.x.toFloat() * density
    val y = drawing.position.y.toFloat() * density
    val w = drawing.width * density
    val h = drawing.height * density
    val stroke = Stroke(drawing.stroke * density)
    when (drawing.type) {
        "rectangle" -> drawRect(drawing.color, Offset(x, y), Size(w, h), style = stroke)
        "circle" -> drawOval(drawing.color, Offset(x, y), Size(w, h), style = stroke)
        "triangle" -> drawPath(Path().apply {
            moveTo(x + w / 2, y); lineTo(x + w, y + h); lineTo(x, y + h); close()
        }, drawing.color, style = stroke)
        "line", "arrow" -> {
            drawLine(drawing.color, Offset(x, y + h), Offset(x + w, y), drawing.stroke * density)
            if (drawing.type == "arrow") drawPath(Path().apply {
                moveTo(x + w, y); lineTo(x + w - 15 * density, y + 4 * density)
                lineTo(x + w - 4 * density, y + 15 * density); close()
            }, drawing.color)
        }
        "freehand" -> if (drawing.points.size >= 2) {
            val minX = drawing.points.minOf { it.x }
            val minY = drawing.points.minOf { it.y }
            val extentX = (drawing.points.maxOf { it.x } - minX).coerceAtLeast(1.0)
            val extentY = (drawing.points.maxOf { it.y } - minY).coerceAtLeast(1.0)
            drawPath(Path().apply { drawing.points.forEachIndexed { index, point ->
                val px = x + ((point.x - minX) / extentX * w).toFloat()
                val py = y + ((point.y - minY) / extentY * h).toFloat()
                if (index == 0) moveTo(px, py) else lineTo(px, py)
            } }, drawing.color, style = stroke)
        }
    }
    if (drawing.text.isNotEmpty()) {
        val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = drawing.color.toArgb()
            textSize = 14 * density; textAlign = Paint.Align.CENTER
        }
        drawing.text.lines().forEachIndexed { index, line ->
            drawContext.canvas.nativeCanvas.drawText(line, x + w / 2,
                y + h / 2 + (index - (drawing.text.lines().size - 1) / 2f) * 18 * density, paint)
        }
    }
}
