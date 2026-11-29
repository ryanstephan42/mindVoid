package com.mindvoid.app

import android.app.Activity
import android.Manifest
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.pm.ResolveInfo
import android.graphics.Bitmap
import android.graphics.Canvas
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.Looper
import android.view.View
import android.widget.FrameLayout
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.TextView
import android.view.ViewGroup
import androidx.test.core.app.ApplicationProvider
import androidx.work.WorkManager
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import org.robolectric.shadows.ShadowSpeechRecognizer
import org.json.JSONObject
import java.io.File

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28], application = MindVoidApp::class, shadows = [ForceConfirmationTest.WorkManagerBootstrap::class])
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class VoiceCaptureTest {
    private lateinit var app: MindVoidApp

    @Before fun setup() {
        app = ApplicationProvider.getApplicationContext()
        app.deleteDatabase("inbox.db")
        ShadowSpeechRecognizer.reset()
    }

    @After fun finish() { WorkManager.getInstance(app).cancelAllWork() }

    private fun speechAvailable() {
        shadowOf(app.packageManager).addResolveInfoForIntent(
            Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH),
            ResolveInfo().apply { activityInfo = ActivityInfo().apply {
                packageName = "synthetic.speech"; name = "synthetic.speech.Capture"
            } })
    }

    @Test fun finalResultSurvivesRecreationAndDoubleTapWithoutDuplicateInsertion() {
        speechAvailable()
        app.store.saveCamera(VoidCamera(ThoughtPosition(300.0, 200.0)))
        val controller = Robolectric.buildActivity(VoiceCaptureActivity::class.java).setup()
        val activity = controller.get()
        val request = shadowOf(activity).nextStartedActivityForResult
        assertTrue(request.intent.getBooleanExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, false))
        controller.newIntent(Intent("com.mindvoid.app.VOICE_CAPTURE"))
        assertNull(shadowOf(activity).nextStartedActivityForResult)
        controller.recreate()
        val restored = controller.get()
        assertNull(shadowOf(restored).nextStartedActivityForResult)
        val result = Intent().putStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS,
            arrayListOf("Fix the synthetic lamp"))
        restored.onActivityResult(request.requestCode, Activity.RESULT_OK, result)
        restored.onActivityResult(request.requestCode, Activity.RESULT_OK, result)
        val item = app.store.list().single()
        assertEquals("Fix the synthetic lamp", item.local.getString("content"))
        assertEquals(215.0, item.position.x, 0.001)
        assertTrue(item.dirty)
        assertFalse(item.local.getBoolean("needs_action"))
        assertFalse(WorkManager.getInstance(app).getWorkInfosForUniqueWork("mindvoid-sync").get().isEmpty())
        controller.pause().stop().destroy()
    }

    @Test fun cancellationAndLateFinalResultNeverInsertAThought() {
        speechAvailable()
        val controller = Robolectric.buildActivity(VoiceCaptureActivity::class.java).setup()
        val activity = controller.get()
        val request = shadowOf(activity).nextStartedActivityForResult
        activity.onActivityResult(request.requestCode, Activity.RESULT_CANCELED, null)
        activity.onActivityResult(request.requestCode, Activity.RESULT_OK,
            Intent().putStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS, arrayListOf("Do not save this")))
        assertTrue(app.store.list().isEmpty())
        controller.pause().stop().destroy()
    }

    @Test fun unavailableServiceAndEmptyFinalResultDoNotCreateCapture() {
        val unavailable = Robolectric.buildActivity(VoiceCaptureActivity::class.java).setup()
        assertNull(shadowOf(unavailable.get()).nextStartedActivityForResult)
        assertTrue(app.store.list().isEmpty())
        unavailable.pause().stop().destroy()
        speechAvailable()
        app.store.beginVoiceSession(retry = true)
        val controller = Robolectric.buildActivity(VoiceCaptureActivity::class.java).setup()
        val request = shadowOf(controller.get()).nextStartedActivityForResult
        controller.get().onActivityResult(request.requestCode, Activity.RESULT_OK,
            Intent().putStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS, arrayListOf("  ")))
        assertTrue(app.store.list().isEmpty())
        controller.pause().stop().destroy()
    }

    @Test fun widgetClickTargetsCaptureAndSessionReceiptPreventsReinsertionAfterDeletion() {
        val views = VoiceWidget.views(app, 17).apply(app, FrameLayout(app))
        views.findViewById<ImageButton>(R.id.voice_button).performClick()
        assertEquals(VoiceCaptureActivity::class.java.name, shadowOf(app).nextStartedActivity.component?.className)
        views.measure(View.MeasureSpec.makeMeasureSpec(160, View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(160, View.MeasureSpec.EXACTLY))
        views.layout(0, 0, 160, 160)
        System.getenv("MINDVOID_WIDGET_PREVIEW")?.let { path ->
            val image = Bitmap.createBitmap(160, 160, Bitmap.Config.ARGB_8888)
            views.draw(Canvas(image))
            File(path).outputStream().use { image.compress(Bitmap.CompressFormat.PNG, 100, it) }
        }
        app.store.saveAutoApproval(JSONObject().put("enabled", true).put("effective", true)
            .put("revision", 7).put("configuration_hash", "a".repeat(64)))
        app.store.bindIdentity(JSONObject().put("protocol", 1)
            .put("server_id", "b71ecc9f-aaec-433c-9b57-9e803faf3ba3"))
        val session = app.store.beginVoiceSession()
        val id = app.store.save(null, "", "Synthetic receipt", false, voiceSession = session)
        assertEquals(7, app.store.nextOperation()!!.payload.getInt("approval_policy_revision"))
        Store(app, "inbox.db").use { reopened ->
            assertEquals(id, reopened.save(null, "", "Duplicate result", false, voiceSession = session))
            reopened.delete(id)
            assertEquals(id, reopened.save(null, "", "Late result", false, voiceSession = session))
            assertEquals(1, reopened.list().size)
            assertTrue(reopened.list().single().deleted)
        }
    }

    @Test @Config(sdk = [33])
    fun deniedMicrophoneDoesNotStartOnDeviceSpeechOrInsert() {
        ShadowSpeechRecognizer.setIsOnDeviceRecognitionAvailable(true)
        shadowOf(app).denyPermissions(Manifest.permission.RECORD_AUDIO)
        val controller = Robolectric.buildActivity(VoiceCaptureActivity::class.java).setup()
        controller.get().onRequestPermissionsResult(100, arrayOf(Manifest.permission.RECORD_AUDIO),
            intArrayOf(PackageManager.PERMISSION_DENIED))
        assertNull(ShadowSpeechRecognizer.getLatestSpeechRecognizer())
        assertTrue(app.store.list().isEmpty())
        controller.pause().stop().destroy()
    }

    @Test @Config(sdk = [33])
    fun onDevicePartialAndBackgroundLateResultCannotSave() {
        ShadowSpeechRecognizer.setIsOnDeviceRecognitionAvailable(true)
        shadowOf(app).grantPermissions(Manifest.permission.RECORD_AUDIO)
        val controller = Robolectric.buildActivity(VoiceCaptureActivity::class.java).setup()
        shadowOf(Looper.getMainLooper()).idle()
        val latest = ShadowSpeechRecognizer.getLatestSpeechRecognizer()
        val content = controller.get().findViewById<ViewGroup>(android.R.id.content).getChildAt(0) as LinearLayout
        assertNotNull((content.getChildAt(0) as TextView).text.toString(), latest)
        val speech = shadowOf(latest)
        val result = Bundle().apply { putStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION,
            arrayListOf("Synthetic voice")) }
        speech.triggerOnPartialResults(result)
        assertTrue(app.store.list().isEmpty())
        controller.pause().stop()
        assertTrue(speech.isDestroyed)
        speech.triggerOnResults(result)
        assertTrue(app.store.list().isEmpty())
        controller.destroy()
    }
}
