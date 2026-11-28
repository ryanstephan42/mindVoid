package com.mindvoid.app

import android.app.Application
import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.click
import androidx.compose.ui.test.longClick
import androidx.compose.ui.test.swipe
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28], application = Application::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class ThoughtGestureTest {
    @get:Rule val compose = createAndroidComposeRule<ComponentActivity>()

    private fun item(id: Long, text: String, y: Int, locked: Boolean = false): InboxItem {
        val base = JSONObject().put("id", id).put("title", JSONObject.NULL).put("content", text)
            .put("created_at", "2026-11-28T15:00:00Z").put("revision", "a".repeat(64))
            .put("needs_action", false).put("x_pos", -130).put("y_pos", y).put("is_locked", locked)
        return InboxItem("synthetic-$id", id, captureFields(base), base, false, 1, false, null)
    }

    @Test
    fun longPressBadgeTapAndDragStaySeparateOnTheRenderedSurface() {
        val thought = item(7, "Fix the lamp", -150)
        val items = listOf(thought, item(8, "Dentist on the 15th", -20), item(9, "Shelf action created", 110))
        val sizes = mutableMapOf<String, Size>()
        val dimensions = mutableStateOf(Size.Zero)
        var edits = 0
        var actions = 0
        var forces = 0
        var moves = 0
        var cameraChanges = 0
        var cameraSaves = 0
        compose.setContent {
            MaterialTheme {
                VoidSurface(items, SavedMap(emptyList(), emptyList(), null), VoidCamera(),
                    dimensions.value, sizes, null,
                    Modifier.fillMaxSize().onSizeChanged { dimensions.value = Size(it.width.toFloat(), it.height.toFloat()) },
                    onCamera = { cameraChanges++ }, onCameraSaved = { cameraSaves++ },
                    onEdit = { edits++ }, onMove = { _, _ -> moves++ },
                    onSpaceTap = {}, actionMarks = mapOf(thought.id to ThoughtActionMark.Recommended,
                        items[1].id to ThoughtActionMark.NeedsDetails, items[2].id to ThoughtActionMark.Completed),
                    onAction = { actions++ }, onForce = { forces++ })
            }
        }
        compose.onNodeWithText("Fix the lamp", useUnmergedTree = true).performTouchInput {
            longClick(Offset(20f, centerY))
        }
        assertEquals(1, forces); assertEquals(0, edits); assertEquals(0, moves)
        compose.onNodeWithContentDescription(ThoughtActionMark.Recommended.label, useUnmergedTree = true)
            .performTouchInput { click() }
        assertEquals(1, actions); assertEquals(0, edits); assertEquals(0, moves)
        compose.onNodeWithText("Fix the lamp", useUnmergedTree = true).performTouchInput {
            swipe(Offset(20f, centerY), Offset(90f, centerY), 800)
        }
        assertEquals(1, moves); assertEquals(1, forces); assertEquals(0, edits)
        compose.onNodeWithText("Fix the lamp", useUnmergedTree = true).performTouchInput {
            click(Offset(20f, centerY))
        }
        assertEquals(1, edits)
        compose.onNodeWithText("Fix the lamp", useUnmergedTree = true).performTouchInput {
            down(0, Offset(20f, centerY)); down(1, Offset(70f, centerY))
            moveTo(1, Offset(100f, centerY))
            advanceEventTime(650)
            up(0); up(1)
        }
        assertEquals(1, forces); assertEquals(1, edits); assertEquals(1, moves)
        assertTrue(cameraChanges > 0 && cameraSaves > 0)
        compose.runOnIdle { thought.base!!.put("is_locked", true) }
        compose.onNodeWithText("Fix the lamp", useUnmergedTree = true).performTouchInput {
            swipe(Offset(20f, centerY), Offset(90f, centerY), 800)
        }
        assertEquals(1, moves); assertEquals(1, forces)
        System.getenv("MINDVOID_THOUGHT_PREVIEW")?.let { path ->
            compose.waitForIdle()
            compose.runOnUiThread {
                val root = compose.activity.window.decorView
                val bitmap = Bitmap.createBitmap(root.width, root.height, Bitmap.Config.ARGB_8888)
                root.draw(Canvas(bitmap))
                File(path).outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
                bitmap.recycle()
            }
        }
    }
}
