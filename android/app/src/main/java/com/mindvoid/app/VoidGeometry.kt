package com.mindvoid.app

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import org.json.JSONObject
import kotlin.math.cos
import kotlin.math.sin

data class ThoughtPosition(val x: Double, val y: Double) {
    init { require(x.isFinite() && y.isFinite()) { "Position must be finite" } }
}

fun newThoughtPosition(camera: VoidCamera, count: Int): ThoughtPosition {
    val angle = count * 2.399963229728653
    val radius = if (count == 0) 0.0 else 65.0
    return ThoughtPosition(camera.center.x - 85 + cos(angle) * radius,
        camera.center.y - 25 + sin(angle) * radius)
}

val InboxItem.position: ThoughtPosition get() = ThoughtPosition(
    local.optDouble("x_pos", base?.optDouble("x_pos", 0.0) ?: 0.0),
    local.optDouble("y_pos", base?.optDouble("y_pos", 0.0) ?: 0.0)
)

data class VoidCamera(val center: ThoughtPosition = ThoughtPosition(0.0, 0.0), val zoom: Float = 1f) {
    init { require(zoom.isFinite() && zoom in 0.12f..2.5f) }

    fun screen(point: ThoughtPosition, size: Size, density: Float): Offset = Offset(
        ((point.x - center.x) * density * zoom + size.width / 2).toFloat(),
        ((point.y - center.y) * density * zoom + size.height / 2).toFloat()
    )

    fun world(point: Offset, size: Size, density: Float): ThoughtPosition = ThoughtPosition(
        center.x + (point.x - size.width / 2) / (density * zoom),
        center.y + (point.y - size.height / 2) / (density * zoom)
    )

    fun transform(pan: Offset, scale: Float, anchor: Offset, size: Size, density: Float): VoidCamera {
        val worldAnchor = world(anchor, size, density)
        val nextZoom = (zoom * scale).coerceIn(0.12f, 2.5f)
        return VoidCamera(ThoughtPosition(
            worldAnchor.x - (anchor.x + pan.x - size.width / 2) / (density * nextZoom),
            worldAnchor.y - (anchor.y + pan.y - size.height / 2) / (density * nextZoom)
        ), nextZoom)
    }

    fun json(): String = JSONObject().put("x", center.x).put("y", center.y).put("zoom", zoom).toString()

    companion object {
        fun parse(json: String): VoidCamera = JSONObject(json).let {
            VoidCamera(ThoughtPosition(it.getDouble("x"), it.getDouble("y")), it.getDouble("zoom").toFloat())
        }
    }
}
