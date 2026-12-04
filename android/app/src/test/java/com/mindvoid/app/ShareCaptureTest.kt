package com.mindvoid.app

import android.content.Intent
import android.net.Uri
import android.widget.Button
import android.widget.TextView
import android.view.View
import android.view.ViewGroup
import androidx.work.WorkManager
import org.junit.Assert.*
import org.junit.After
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28], application = MindVoidApp::class, shadows = [ForceConfirmationTest.WorkManagerBootstrap::class])
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class ShareCaptureTest {
    private val app = androidx.test.core.app.ApplicationProvider.getApplicationContext<MindVoidApp>()
    private fun intent() = Intent(Intent.ACTION_SEND).setType("text/plain")
        .putExtra(Intent.EXTRA_TEXT, "Synthetic shared link https://example.invalid/read")
    private fun views(view: View): List<View> = listOf(view) +
        if (view is ViewGroup) (0 until view.childCount).flatMap { views(view.getChildAt(it)) } else emptyList()
    private fun button(activity: ShareCaptureActivity, text: String) =
        views(activity.window.decorView).filterIsInstance<Button>().single { it.text == text }

    @After fun close() {
        WorkManager.getInstance(app).cancelAllWork().result.get(5, TimeUnit.SECONDS)
        app.store.close()
    }

    @Test fun receptionCancelAndInvalidShareNeverPersistThoughts() {
        val preview = Robolectric.buildActivity(ShareCaptureActivity::class.java, intent()).setup()
        assertTrue(app.store.list().isEmpty())
        button(preview.get(), "Cancel").performClick()
        preview.pause().stop().destroy()
        assertTrue(app.store.list().isEmpty())
        for (invalid in listOf(
            intent().setType("image/png"),
            intent().apply { removeExtra(Intent.EXTRA_TEXT) },
            intent().putExtra(Intent.EXTRA_TEXT, "x".repeat(10001)),
            intent().putExtra(Intent.EXTRA_STREAM, Uri.parse("content://synthetic/private")))) {
            val activity = Robolectric.buildActivity(ShareCaptureActivity::class.java, invalid).setup()
            assertFalse(button(activity.get(), "Save thought").isEnabled)
            activity.pause().stop().destroy()
        }
        assertTrue(app.store.list().isEmpty())
    }

    @Test fun recreationDoubleTapAndRedeliveryCreateExactlyOneThoughtPreservingCamera() {
        app.store.saveCamera(VoidCamera(ThoughtPosition(123.0, 456.0), 0.75f))
        val camera = app.store.metadata("camera")
        val activity = Robolectric.buildActivity(ShareCaptureActivity::class.java, intent()).setup()
        activity.recreate()
        System.getenv("MINDVOID_SHARE_PREVIEW")?.let { path ->
            val decor = activity.get().window.decorView
            decor.measure(View.MeasureSpec.makeMeasureSpec(900, View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(1100, View.MeasureSpec.EXACTLY))
            decor.layout(0, 0, 900, 1100)
            val image = android.graphics.Bitmap.createBitmap(900, 1100, android.graphics.Bitmap.Config.ARGB_8888)
            decor.draw(android.graphics.Canvas(image))
            java.io.File(path).outputStream().use { image.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, it) }
        }
        val save = button(activity.get(), "Save thought")
        save.performClick()
        save.performClick()
        assertEquals(1, app.store.list().size)
        assertEquals("Synthetic shared link https://example.invalid/read", app.store.list().single().local.getString("content"))
        assertEquals(camera, app.store.metadata("camera"))
        activity.pause().stop().destroy()
        val redelivery = Robolectric.buildActivity(ShareCaptureActivity::class.java, intent()).setup()
        assertFalse(button(redelivery.get(), "Save thought").isEnabled)
        assertTrue(views(redelivery.get().window.decorView).filterIsInstance<TextView>()
            .any { it.text == "This share was already saved" })
        assertEquals(1, app.store.list().size)
        redelivery.pause().stop().destroy()
    }
}
