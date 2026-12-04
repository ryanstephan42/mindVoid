package com.mindvoid.app

import androidx.compose.foundation.Canvas
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import org.json.JSONObject

enum class ThoughtActionMark(val label: String) {
    Recommended("Review recommended action"),
    Processing("Action is processing"),
    NeedsDetails("Action needs more details"),
    Error("Action needs attention"),
    Receipts("View action receipts"),
    Completed("Remove completed thought")
}

fun thoughtActionState(item: InboxItem, saved: JSONObject?): JSONObject? {
    val states = saved?.optJSONArray("thought_states") ?: return null
    return (0 until states.length()).map { states.getJSONObject(it) }.firstOrNull {
        proposalMatchesLocal(it, item)
    }
}

fun thoughtActionRecord(state: JSONObject?, saved: JSONObject?): JSONObject? {
    val id = state?.optString("job_id") ?: return null
    val records = saved?.optJSONArray("proposals") ?: return null
    return (0 until records.length()).map { records.getJSONObject(it) }.firstOrNull { it.optString("id") == id }
}

fun thoughtActionMark(state: JSONObject?, record: JSONObject?): ThoughtActionMark? {
    if (state == null) return null
    if (state.optBoolean("completed")) return ThoughtActionMark.Completed
    if (record?.optString("notice_status") in setOf("failed", "uncertain", "retrying")) return ThoughtActionMark.Error
    return when (state.optString("status")) {
        "proposed" -> if (record?.optJSONObject("action") != null) ThoughtActionMark.Recommended else ThoughtActionMark.Error
        "queued", "classifying", "approved", "preparing", "sending", "done" -> ThoughtActionMark.Processing
        "needs_details" -> ThoughtActionMark.NeedsDetails
        "failed", "uncertain", "held" -> ThoughtActionMark.Error
        else -> if (state.optInt("receipt_count") > 0) ThoughtActionMark.Receipts else null
    }

}

fun receiptBelongsToThought(record: JSONObject, item: InboxItem?): Boolean {
    if (item == null) return false
    if (proposalMatchesLocal(record, item)) return true
    val source = record.optJSONObject("historical_source") ?: return false
    val base = item.base ?: return false
    return record.optLong("thought_id") == item.serverId &&
        java.time.Instant.parse(source.getString("created_at")) == java.time.Instant.parse(base.getString("created_at"))
}

@Composable
fun ThoughtActionGlyph(mark: ThoughtActionMark, modifier: Modifier, tint: Color? = null) {
    Canvas(modifier) {
        val color = tint ?: when (mark) {
            ThoughtActionMark.Recommended -> Color(0xFF2563EB)
            ThoughtActionMark.NeedsDetails, ThoughtActionMark.Error -> Color(0xFFB45309)
            else -> Color(0xFF64748B)
        }
        val unit = size.minDimension / 24f
        fun point(x: Float, y: Float) = Offset(x * unit, y * unit)
        val stroke = 1.7f * unit
        when (mark) {
            ThoughtActionMark.Completed -> {
                drawLine(color, point(5f, 6f), point(19f, 6f), stroke)
                drawPath(Path().apply {
                    moveTo(7f * unit, 6f * unit); lineTo(8f * unit, 20f * unit)
                    lineTo(16f * unit, 20f * unit); lineTo(17f * unit, 6f * unit)
                    moveTo(9f * unit, 6f * unit); lineTo(9f * unit, 3f * unit)
                    lineTo(15f * unit, 3f * unit); lineTo(15f * unit, 6f * unit)
                }, color, style = Stroke(stroke))
                drawLine(color, point(10f, 9f), point(10.5f, 17f), stroke)
                drawLine(color, point(14f, 9f), point(13.5f, 17f), stroke)
            }
            ThoughtActionMark.Recommended -> drawPath(Path().apply {
                moveTo(12f * unit, 2f * unit); lineTo(14.5f * unit, 9.5f * unit)
                lineTo(22f * unit, 12f * unit); lineTo(14.5f * unit, 14.5f * unit)
                lineTo(12f * unit, 22f * unit); lineTo(9.5f * unit, 14.5f * unit)
                lineTo(2f * unit, 12f * unit); lineTo(9.5f * unit, 9.5f * unit); close()
            }, color)
            ThoughtActionMark.Processing, ThoughtActionMark.Receipts -> {
                drawCircle(color, 8f * unit, point(12f, 12f), style = Stroke(stroke))
                drawLine(color, point(12f, 7f), point(12f, 12f), stroke)
                drawLine(color, point(12f, 12f), point(16f, 14f), stroke)
            }
            ThoughtActionMark.NeedsDetails, ThoughtActionMark.Error -> {
                drawCircle(color, 9f * unit, point(12f, 12f), style = Stroke(stroke))
                drawLine(color, point(12f, 6f), point(12f, 13f), stroke)
                drawCircle(color, 1f * unit, point(12f, 17f))
            }
        }
    }
}
