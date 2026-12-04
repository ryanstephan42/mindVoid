package com.mindvoid.app

import android.app.Application
import android.app.Activity
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.pm.ResolveInfo
import android.speech.RecognizerIntent
import android.os.SystemClock
import android.view.MotionEvent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.click
import androidx.compose.ui.test.down
import androidx.compose.ui.test.hasAnyAncestor
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isDialog
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.longClick
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.swipe
import androidx.compose.ui.test.up
import androidx.test.core.app.ApplicationProvider
import androidx.work.WorkManager
import androidx.work.Configuration
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.sync.withLock
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.ExternalResource
import org.junit.rules.RuleChain
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Robolectric
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import org.robolectric.annotation.RealObject
import org.robolectric.shadows.ShadowApplication
import org.robolectric.shadows.ShadowDialog
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.TimeUnit
import java.io.File
import java.time.Duration
import android.os.Looper

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28], application = MindVoidApp::class, shadows = [ForceConfirmationTest.WorkManagerBootstrap::class])
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class ForceConfirmationTest {
    @Implements(Application::class)
    class WorkManagerBootstrap : ShadowApplication() {
        @RealObject private lateinit var application: Application
        @Implementation
        fun onCreate() {
            // Robolectric does not initialize Startup's provider before Application.onCreate.
            if (!WorkManager.isInitialized()) {
                WorkManager.initialize(application, Configuration.Builder().build())
            }
        }
    }

    private val compose = createAndroidComposeRule<MainActivity>()
    private val server = MockWebServer()
    private val writes = CopyOnWriteArrayList<Pair<String, JSONObject>>()
    private lateinit var app: MindVoidApp
    private var needsDetails = false
    private var inferredCalendar = false
    private var namedList: String? = null
    private var multiReceipts = false
    private var multipleQuestions = false
    private var syntheticPolicy = JSONObject().put("enabled", true).put("effective", true)
        .put("revision", 7).put("configuration_hash", "f".repeat(64))
        .put("configured_kinds", JSONArray().put("family_task").put("calendar_event"))
        .put("selected_kinds", JSONArray().put("family_task").put("calendar_event"))
    private val clarificationQuestion = "Which full date should the appointment have?"
    private var remote = JSONObject().put("id", 7).put("title", JSONObject.NULL)
        .put("content", "Synthetic fix").put("created_at", "2026-11-28T15:00:00Z")
        .put("needs_action", false).put("x_pos", -100).put("y_pos", -80)
        .put("is_locked", false).put("revision", "a".repeat(64))

    private fun snapshot() = JSONObject().put("protocol", 1)
        .put("server_id", "24c06099-1b9c-4f12-b06f-eed4a3804042")
        .put("thoughts", JSONArray().put(remote)).put("links", JSONArray()).put("drawings", JSONArray())
        .put("capabilities", JSONArray().put("thought_positions").put("thought_proposals"))

    private fun proposals(): JSONObject {
        val source = captureFields(remote).put("created_at", remote.getString("created_at"))
        val record = JSONObject().put("id", "synthetic-job").put("thought_id", 7)
            .put("source_revision", "c".repeat(64)).put("proposal_hash", "d".repeat(64))
            .put("source", source).put("status", "proposed")
            .put("task", JSONObject().put("title", "Synthetic task")
                .put("description", "Only the fake API can receive this. ".repeat(20)).put("priority", "MEDIUM")
                .put("dueDate", JSONObject.NULL).put("type", "FAMILY").put("isRepeating", false))
            .put("action", JSONObject().put("kind", "family_task").put("title", "Synthetic task")
                .put("description", "Only the fake API can receive this. ".repeat(20)).put("due_at", JSONObject.NULL)
                .put("details", JSONObject.NULL).put("destination", JSONObject().put("label", "Synthetic board")))
        val state = JSONObject().put("thought_id", 7).put("source_revision", "c".repeat(64))
            .put("source", source).put("status", "proposed").put("completed", false)
            .put("job_id", "synthetic-job")
        if (inferredCalendar) record.put("task", JSONObject.NULL).put("action", JSONObject()
            .put("kind", "calendar_event").put("title", "Doctor appointment").put("description", "Synthetic calendar")
            .put("details", JSONObject().put("start_at", "2026-12-02T21:00:00Z")
                .put("end_at", "2026-12-02T22:00:00Z").put("timezone", "America/New_York").put("location", "")
                .put("inferences", JSONObject().put("time_of_day", JSONObject()
                    .put("value", "PM").put("reason", "Daytime clinic"))
                    .put("duration", JSONObject().put("minutes", 60).put("reason", "One-hour fallback")))))
        namedList?.let { type ->
            val action = record.getJSONObject("action")
            if (type == "GROCERY") {
                record.put("task", JSONObject.NULL)
                action.put("kind", "grocery_item").put("title", "Air filters")
                    .put("description", "Add air filters to the shared grocery list.")
                    .put("details", JSONObject().put("name", "air filters").put("quantity", "2")
                        .put("details", "20 x 20"))
                    .put("destination", JSONObject().put("label", "Grocery List").put("list_type", type))
            } else {
                record.getJSONObject("task").put("type", type)
                action.put("details", JSONObject().put("list_type", type))
                    .put("destination", JSONObject().put("label", "Gift Ideas").put("list_type", type)
                        .put("assignee", JSONObject().put("name", "Test member")))
            }
        }
        if (needsDetails) {
            record.put("status", "needs_details").put("task", JSONObject.NULL).put("action", JSONObject.NULL)
                .put("proposal", JSONObject().put("kind", "clarification").put("reason", clarificationQuestion))
            state.put("status", "needs_details")
        }
        val records = JSONArray().put(record)
        if (multiReceipts) {
            val held = JSONObject(record.toString()).put("id", "held-action").put("status", "held")
                .put("task", JSONObject.NULL).put("action", JSONObject()
                    .put("kind", "grocery_item").put("title", "Milk").put("description", "Shared grocery addition")
                    .put("due_at", JSONObject.NULL).put("details", JSONObject().put("name", "milk")
                        .put("quantity", JSONObject.NULL).put("details", JSONObject.NULL))
                    .put("destination", JSONObject().put("label", "Grocery List").put("list_type", "GROCERY")))
                .put("duplicate", JSONObject().put("hash", "e".repeat(64)).put("evidence", JSONObject()
                    .put("coverage", JSONArray().put("Active grocery items"))
                    .put("error", JSONObject.NULL).put("candidates", JSONArray().put(JSONObject()
                        .put("provider_id", "existing-milk").put("title", "milk").put("state", "active")))))
            record.put("status", "done").put("external_id", "created-task")
            record.getJSONObject("task").put("description", "Already created, not household completed.")
            record.getJSONObject("action").put("description", "Already created, not household completed.")
            val proposed = JSONObject(record.toString()).put("id", "independent-action")
                .put("status", "proposed").put("external_id", JSONObject.NULL)
            records.put(held).put(proposed)
            if (multipleQuestions) repeat(2) { index ->
                records.put(JSONObject(record.toString()).put("id", "question-$index")
                    .put("status", "needs_details").put("task", JSONObject.NULL).put("action", JSONObject.NULL)
                    .put("external_id", JSONObject.NULL).put("proposal", JSONObject()
                        .put("kind", "clarification").put("reason", "Missing synthetic detail $index")))
            }
            state.put("status", "held").put("job_id", "held-action")
        }
        return JSONObject().put("proposals", records)
            .put("thought_states", JSONArray().put(state))
    }

    private val fixture = object : ExternalResource() {
        override fun before() {
            server.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    val path = request.path!!
                    if (request.method == "GET") return when (path) {
                        "/sync/snapshot" -> MockResponse().setBody(snapshot().toString())
                        "/processing/proposals" -> MockResponse().setBody(proposals().toString())
                        "/processing/auto-approval" -> MockResponse().setBody(syntheticPolicy.toString())
                        else -> MockResponse().setResponseCode(404)
                    }
                    val payload = JSONObject(request.body.readUtf8())
                    writes.add(path to payload)
                    return when (path) {
                        "/processing/auto-approval" -> {
                            syntheticPolicy.put("selected_kinds", payload.getJSONArray("selected_kinds"))
                                .put("revision", 8).put("enabled", payload.getBoolean("enabled"))
                            MockResponse().setBody(syntheticPolicy.toString())
                        }
                        "/sync/operations" -> {
                            val fields = payload.getJSONObject("fields")
                            remote = JSONObject(remote.toString()).apply {
                                fields.keys().forEach { put(it, fields.get(it)) }
                                put("revision", "b".repeat(64))
                            }
                            if (fields.has("content")) needsDetails = false
                            MockResponse().setBody(JSONObject().put("thought", remote).toString())
                        }
                        "/processing/thoughts/7/force" -> MockResponse().setBody("{}")
                        else -> MockResponse().setResponseCode(409)
                    }
                }
            }
            server.start()
            app = ApplicationProvider.getApplicationContext()
            app.credentials.save(Connection(server.url("/").toString().trimEnd('/'), null))
            app.store.bindIdentity(snapshot())
            app.store.acceptSnapshot(snapshot())
            app.store.saveProposals(proposals())
            app.store.saveCamera(VoidCamera())
        }

        override fun after() {
            WorkManager.getInstance(app).cancelAllWork().result.get(5, TimeUnit.SECONDS)
            server.shutdown()
            app.store.close()
        }
    }

    @get:Rule val rule: RuleChain = RuleChain.outerRule(fixture).around(compose)

    private fun thought() = compose.onNode(
        hasText("Synthetic fix") and !hasAnyAncestor(isDialog()), useUnmergedTree = true)

    private fun assertNoForceOrApproval() {
        assertFalse(writes.any { it.first.contains("/force") || it.first.endsWith("/approve") })
    }

    private fun touchConfirmation(releaseOnly: Boolean) {
        val confirmation = compose.onNodeWithText("Interpret as action").fetchSemanticsNode()
        compose.runOnUiThread {
            val position = confirmation.positionInWindow + Offset(
                confirmation.size.width / 2f, confirmation.size.height / 2f)
            val decor = ShadowDialog.getLatestDialog().window!!.decorView
            assertTrue(position.x > 0 && position.x < decor.width && position.y > 0 && position.y < decor.height)
            val now = SystemClock.uptimeMillis()
            fun dispatch(action: Int, time: Long) {
                val event = MotionEvent.obtain(now, time, action, position.x, position.y, 0)
                try { decor.dispatchTouchEvent(event) } finally { event.recycle() }
            }
            if (!releaseOnly) dispatch(MotionEvent.ACTION_DOWN, now)
            dispatch(MotionEvent.ACTION_UP, now + 30)
        }
    }

    private fun waitForReview() {
        compose.onNodeWithText("Action for this thought").assertIsDisplayed()
        compose.waitUntil(10000) {
            compose.onAllNodesWithText("Back to the Void").fetchSemanticsNodes().any {
                !it.config.contains(androidx.compose.ui.semantics.SemanticsProperties.Disabled)
            }
        }
    }

    @Test(timeout = 90000)
    fun inAppMicUsesSameSheetPreservingDraftViewportAndExactlyOneFinalThought() {
        val draft = compose.onNodeWithContentDescription("What's on your mind?")
        draft.performTextReplacement("Unsent synthetic draft")
        compose.onNodeWithContentDescription("Dictate a thought").assertIsDisplayed().performTouchInput { click() }
        val intent = shadowOf(app).nextStartedActivity
        assertEquals(VoiceCaptureActivity.captureIntent(app).component, intent.component)
        assertEquals("com.mindvoid.app.VOICE_CAPTURE", intent.action)
        val camera = app.store.metadata("camera")
        draft.assertTextEquals("Unsent synthetic draft")
        shadowOf(app.packageManager).addResolveInfoForIntent(
            Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH),
            ResolveInfo().apply { activityInfo = ActivityInfo().apply {
                packageName = "synthetic.speech"; name = "synthetic.speech.Capture"
            } })
        val canceled = Robolectric.buildActivity(VoiceCaptureActivity::class.java, intent).setup()
        fun speechRequest(activity: Activity): org.robolectric.shadows.ShadowActivity.IntentForResult? {
            while (true) {
                val next = shadowOf(activity).nextStartedActivityForResult ?: return null
                if (next.intent.action == RecognizerIntent.ACTION_RECOGNIZE_SPEECH) return next
            }
        }
        assertNotNull(speechRequest(canceled.get()))
        canceled.get().onBackPressedDispatcher.onBackPressed()
        canceled.pause().stop().destroy()
        draft.assertTextEquals("Unsent synthetic draft")
        assertEquals(1, app.store.list().size)
        assertEquals(camera, app.store.metadata("camera"))
        app.store.beginVoiceSession(retry = true)
        runBlocking { app.syncMutex.lock() }
        try {
            val capture = Robolectric.buildActivity(VoiceCaptureActivity::class.java, intent).setup()
            val request = speechRequest(capture.get())!!
            capture.newIntent(intent)
            assertNull(speechRequest(capture.get()))
            val result = Intent().putStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS,
                arrayListOf("New synthetic dictated thought"))
            compose.runOnUiThread {
                capture.get().onActivityResult(request.requestCode, Activity.RESULT_OK, result)
                capture.get().onActivityResult(request.requestCode, Activity.RESULT_OK, result)
            }
            assertEquals("request=${request.requestCode}, session=${app.store.metadata("voice_session")}, " +
                "capture=${capture.get().isFinishing}", 2, app.store.list().size)
            compose.waitUntil(10000) { app.store.list().size == 2 }
            compose.onNodeWithText("New synthetic dictated thought").assertIsDisplayed()
            draft.assertTextEquals("Unsent synthetic draft")
            assertEquals(camera, app.store.metadata("camera"))
            System.getenv("MINDVOID_INAPP_MIC_PREVIEW")?.let { path ->
                compose.runOnUiThread {
                    val decor = compose.activity.window.decorView
                    val image = android.graphics.Bitmap.createBitmap(decor.width, decor.height,
                        android.graphics.Bitmap.Config.ARGB_8888)
                    decor.draw(android.graphics.Canvas(image))
                    File(path).outputStream().use {
                        image.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, it)
                    }
                }
            }
            shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(1500))
            assertTrue(capture.get().isFinishing)
            capture.pause().stop().destroy()
            draft.assertTextEquals("Unsent synthetic draft")
            assertEquals(camera, app.store.metadata("camera"))
        } finally { app.syncMutex.unlock() }
    }

    @Test(timeout = 90000)
    fun sharePreviewCancelSaveKeepsTypedDraftAndExistingVoidViewport() {
        val draft = compose.onNodeWithContentDescription("What's on your mind?")
        draft.performTextReplacement("Keep my unsent draft")
        val camera = app.store.metadata("camera")
        val intent = Intent(Intent.ACTION_SEND).setType("text/plain")
            .putExtra(Intent.EXTRA_TEXT, "Synthetic shared thought")
        fun button(activity: ShareCaptureActivity, text: String): android.widget.Button {
            fun nodes(view: android.view.View): List<android.view.View> = listOf(view) +
                if (view is android.view.ViewGroup) (0 until view.childCount).flatMap {
                    nodes(view.getChildAt(it)) } else emptyList()
            return nodes(activity.window.decorView).filterIsInstance<android.widget.Button>().single { it.text == text }
        }
        runBlocking { app.syncMutex.lock() }
        try {
            val cancel = Robolectric.buildActivity(ShareCaptureActivity::class.java, intent).setup()
            button(cancel.get(), "Cancel").performClick()
            cancel.pause().stop().destroy()
            draft.assertTextEquals("Keep my unsent draft")
            assertEquals(1, app.store.list().size)
            val capture = Robolectric.buildActivity(ShareCaptureActivity::class.java, intent).setup()
            button(capture.get(), "Save thought").performClick()
            capture.pause().stop().destroy()
            assertEquals(2, app.store.list().size)
            draft.assertTextEquals("Keep my unsent draft")
            assertEquals(camera, app.store.metadata("camera"))
            assertNull(shadowOf(app).nextStartedActivity)
        } finally { app.syncMutex.unlock() }
    }

    @Test(timeout = 90000)
    fun selectedKindPreferencesRequireExplicitApplyAndSendExactReviewedSelection() {
        compose.onNodeWithContentDescription("More").performTouchInput { click() }
        compose.onNodeWithText("Action preferences").performTouchInput { click() }
        compose.waitUntil(10000) { compose.onAllNodesWithText("Calendar events").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithContentDescription("Automatically approve Calendar events")
            .performScrollTo().assertIsDisplayed().performTouchInput { click() }
        assertFalse(writes.any { it.first == "/processing/auto-approval" })
        compose.onNodeWithText("Review selected kinds").performTouchInput { click() }
        assertFalse(writes.any { it.first == "/processing/auto-approval" })
        compose.onNodeWithText("Apply to future captures").performTouchInput { click() }
        compose.waitUntil(10000) { writes.any { it.first == "/processing/auto-approval" } }
        val decision = writes.single { it.first == "/processing/auto-approval" }.second
        assertEquals(7, decision.getInt("revision"))
        assertEquals(listOf("family_task"), (0 until decision.getJSONArray("selected_kinds").length())
            .map { decision.getJSONArray("selected_kinds").getString(it) })
        compose.waitUntil(10000) { app.store.metadata("auto_approval")?.let(::JSONObject)?.optInt("revision") == 8 }
        compose.onNodeWithText("Back to the Void").performTouchInput { click() }
    }

    @Test(timeout = 90000)
    fun multipleMissingDetailsRemainIndependentlyEditableAlongsideSuccessfulActions() {
        compose.runOnUiThread {
            multiReceipts = true
            multipleQuestions = true
            app.store.saveProposals(proposals())
        }
        compose.onNodeWithContentDescription(ThoughtActionMark.Error.label, useUnmergedTree = true)
            .performTouchInput { click() }
        waitForReview()
        compose.onNodeWithText("Missing synthetic detail 0").assertExists()
        compose.onNodeWithText("Missing synthetic detail 1").assertExists()
        compose.onAllNodesWithText("Add details for this action")[1]
            .performScrollTo().performTouchInput { click() }
        compose.onNodeWithText("Missing synthetic detail 1").assertIsDisplayed()
        compose.onNodeWithText("Save and review").assertExists()
        assertNoForceOrApproval()
        compose.onNodeWithText("Cancel").performTouchInput { click() }
    }

    @Test(timeout = 90000)
    fun multiActionReceiptsShowPartialDeliveryAndBoundDuplicateDecision() {
        compose.runOnUiThread {
            multiReceipts = true
            app.store.saveProposals(proposals())
        }
        compose.onNodeWithContentDescription(ThoughtActionMark.Error.label, useUnmergedTree = true)
            .performTouchInput { click() }
        waitForReview()
        compose.onNodeWithText("Destination reference: created-task").assertExists()
        compose.onNodeWithText("Created in the family task board; household work is not marked complete").assertExists()
        compose.onNodeWithText("Held for duplicate review; other actions can proceed").assertExists()
        compose.onNodeWithText("Possible duplicate: milk - active").assertExists()
        compose.onNodeWithText("Keep existing; do not create").performScrollTo().assertIsEnabled()
        System.getenv("MINDVOID_MULTI_PREVIEW")?.let { path ->
            compose.runOnUiThread {
                val decor = ShadowDialog.getLatestDialog().window!!.decorView
                val image = android.graphics.Bitmap.createBitmap(decor.width, decor.height,
                    android.graphics.Bitmap.Config.ARGB_8888)
                decor.draw(android.graphics.Canvas(image))
                File(path).outputStream().use { image.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, it) }
            }
        }
        assertNoForceOrApproval()
        compose.onNodeWithText("Keep existing; do not create").performTouchInput { click() }
        compose.waitUntil(10000) { writes.any { it.second.optString("duplicate_decision") == "keep_existing" } }
        val action = writes.single { it.second.optString("duplicate_decision") == "keep_existing" }
        assertEquals("/processing/proposals/held-action/dismiss", action.first)
        assertEquals("e".repeat(64), action.second.getString("duplicate_hash"))
        waitForReview()
        compose.onNodeWithText("Back to the Void").performTouchInput { click() }
    }

    @Test(timeout = 90000)
    fun namedListReviewShowsGroceryItemNotTodoAndTypedTaskAssignment() {
        compose.runOnUiThread {
            namedList = "GROCERY"
            app.store.saveProposals(proposals())
        }
        compose.onNodeWithContentDescription(ThoughtActionMark.Recommended.label, useUnmergedTree = true)
            .performTouchInput { click() }
        waitForReview()
        compose.onNodeWithText("Item: air filters").assertExists()
        compose.onNodeWithText("Quantity: 2").assertExists()
        compose.onNodeWithText("Details: 20 x 20").assertExists()
        compose.onNodeWithText("Shared grocery item, not an assigned todo.").assertExists()
        compose.onNodeWithText("Unassigned").assertDoesNotExist()
        compose.onNodeWithText("Approve action").assertIsEnabled()
        System.getenv("MINDVOID_LIST_PREVIEW")?.let { path ->
            compose.runOnUiThread {
                val decor = ShadowDialog.getLatestDialog().window!!.decorView
                val image = android.graphics.Bitmap.createBitmap(decor.width, decor.height,
                    android.graphics.Bitmap.Config.ARGB_8888)
                decor.draw(android.graphics.Canvas(image))
                File(path).outputStream().use { image.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, it) }
            }
        }
        compose.onNodeWithText("Back to the Void").performTouchInput { click() }
        compose.runOnUiThread {
            namedList = "GIFT"
            app.store.saveProposals(proposals())
        }
        compose.onNodeWithContentDescription(ThoughtActionMark.Recommended.label, useUnmergedTree = true)
            .performTouchInput { click() }
        waitForReview()
        compose.onNodeWithText("Gift Ideas - medium priority").assertExists()
        compose.onNodeWithText("Assigned to: Test member").assertExists()
        assertNoForceOrApproval()
        compose.onNodeWithText("Approve action").performTouchInput { click() }
        compose.waitUntil(10000) { writes.any { it.first.endsWith("/approve") } }
        val approval = writes.single { it.first.endsWith("/approve") }.second
        assertEquals("family_task", approval.getString("kind"))
        assertEquals("GIFT", approval.getString("list_type"))
        waitForReview()
        compose.onNodeWithText("Back to the Void").performTouchInput { click() }
    }

    @Test(timeout = 90000)
    fun inferredCalendarReviewDisplaysGuessesAndOffersExplicitCorrection() {
        compose.runOnUiThread {
            inferredCalendar = true
            app.store.saveProposals(proposals())
        }
        compose.onNodeWithContentDescription(ThoughtActionMark.Recommended.label, useUnmergedTree = true)
            .performTouchInput { click() }
        waitForReview()
        compose.onNodeWithText("Inferred PM: Daytime clinic").assertExists()
        compose.onNodeWithText("Inferred duration: 60 minutes. One-hour fallback").assertExists()
        compose.onNodeWithText("Correct inferred details").performScrollTo().assertIsEnabled()
            .performTouchInput { click() }
        compose.mainClock.advanceTimeBy(500)
        compose.onNodeWithText("Complete action details").assertIsDisplayed()
        compose.onNodeWithText("Save and review").assertIsNotEnabled()
        assertNoForceOrApproval()
        compose.onNodeWithText("Cancel").performTouchInput { click() }
    }

    @Test(timeout = 90000)
    fun clarificationShowsQuestionAndReturnsEditedThoughtToManualReview() {
        compose.runOnUiThread {
            needsDetails = true
            app.store.saveProposals(proposals())
        }
        compose.onNodeWithContentDescription(ThoughtActionMark.NeedsDetails.label, useUnmergedTree = true)
            .performTouchInput { click() }
        waitForReview()
        compose.onNodeWithText(clarificationQuestion).assertIsDisplayed()
        compose.onNodeWithText("Approve action").assertDoesNotExist()
        compose.onNodeWithText("Add missing details").assertIsDisplayed().assertIsEnabled().performTouchInput { click() }
        compose.mainClock.advanceTimeBy(500)
        compose.onNodeWithText("Complete action details").assertIsDisplayed()
        compose.onNodeWithText(clarificationQuestion).assertIsDisplayed()
        compose.onNodeWithText("Save and review").assertIsNotEnabled()
        compose.onNode(hasSetTextAction() and hasAnyAncestor(isDialog())).performTextReplacement(
            "Doctor appointment December 2, 2026 at 4 PM for 30 minutes")
        compose.onNodeWithText("Save and review").assertIsEnabled().performTouchInput { click() }
        compose.mainClock.advanceTimeBy(500)
        compose.onNodeWithText("Action for this thought").assertIsDisplayed()
        compose.waitUntil(10000) { writes.any { it.first == "/sync/operations" && it.second.has("fields") &&
            it.second.getJSONObject("fields").optString("content").contains("4 PM") } }
        compose.waitUntil(10000) {
            compose.onAllNodesWithText("Approve action").fetchSemanticsNodes().isNotEmpty()
        }
        waitForReview()
        compose.onNodeWithText("Approve action").assertIsDisplayed().assertIsEnabled()
        assertNoForceOrApproval()
        assertFalse(writes.any { it.second.has("approval_policy_revision") })
        compose.onNodeWithText("Back to the Void").performTouchInput { click() }
    }

    @Test(timeout = 90000)
    fun indicatorAndConfirmedForceExposeTheSelectedProposalAndApproval() {
        compose.onNodeWithContentDescription(ThoughtActionMark.Recommended.label, useUnmergedTree = true)
            .performTouchInput { click() }
        waitForReview()
        compose.onNodeWithText("Approve action").assertIsDisplayed().assertIsEnabled()
        compose.onNodeWithText("Deny").assertIsDisplayed().assertIsEnabled()
        compose.onNodeWithText("Back to the Void").performTouchInput { click() }
        assertNoForceOrApproval()

        thought().performTouchInput { longClick(Offset(20f, centerY)) }
        touchConfirmation(releaseOnly = false)
        compose.waitUntil(10000) { writes.any { it.first == "/processing/thoughts/7/force" } }
        compose.waitUntil(10000) {
            compose.onAllNodesWithText("Action for this thought").fetchSemanticsNodes().isNotEmpty()
        }
        waitForReview()
        compose.onNodeWithText("Approve action").assertIsDisplayed().assertIsEnabled()
        compose.onNodeWithText("Deny").assertIsDisplayed().assertIsEnabled()
        assertEquals(1, writes.count { it.first == "/processing/thoughts/7/force" })
        assertFalse(writes.any { it.first.endsWith("/approve") || it.first.endsWith("/dismiss") })
        compose.onNodeWithText("Back to the Void").performTouchInput { click() }
        compose.onNodeWithText("Action for this thought").assertDoesNotExist()
    }

    @Test(timeout = 90000)
    fun activityRequiresANewConfirmationTapNotTheOpeningGestureOrItsRelease() {
        thought().performTouchInput { click(Offset(20f, centerY)) }
        compose.onNodeWithText("Thought").assertIsDisplayed()
        compose.onNodeWithText("Cancel").performTouchInput { click() }
        assertNoForceOrApproval()

        thought().performTouchInput { swipe(Offset(20f, centerY), Offset(70f, centerY), 300) }
        compose.waitUntil(10000) { app.store.list().single().position.x > -100 }
        runBlocking(Dispatchers.IO) {
            app.syncMutex.withLock {
                assertTrue(SyncEngine(app.store, Api(Connection(server.url("/").toString().trimEnd('/'), null))).run())
            }
        }
        compose.waitForIdle()
        assertNoForceOrApproval()

        compose.onNodeWithContentDescription(ThoughtActionMark.Recommended.label, useUnmergedTree = true)
            .performTouchInput { click() }
        compose.onNodeWithText("Action for this thought").assertIsDisplayed()
        compose.waitUntil(10000) {
            compose.onAllNodesWithText("Back to the Void").fetchSemanticsNodes().any { it.config.contains(
                androidx.compose.ui.semantics.SemanticsProperties.Disabled).not() }
        }
        compose.onNodeWithText("Back to the Void").performTouchInput { click() }
        assertNoForceOrApproval()

        thought().performTouchInput { down(Offset(20f, centerY)) }
        compose.mainClock.advanceTimeBy(650)
        compose.onNodeWithText("Force action").assertIsDisplayed()
        touchConfirmation(releaseOnly = true)
        thought().performTouchInput { up() }
        compose.waitForIdle()
        compose.onNodeWithText("Force action").assertIsDisplayed()
        compose.onNodeWithText("Interpret as action").assertIsEnabled()
        assertNoForceOrApproval()
        compose.onNodeWithText("Cancel").performTouchInput { click() }
        compose.onNodeWithText("Force action").assertDoesNotExist()
        assertNoForceOrApproval()

        thought().performTouchInput { longClick(Offset(20f, centerY)) }
        compose.onNodeWithText("Force action").assertIsDisplayed()
        assertNoForceOrApproval()
        touchConfirmation(releaseOnly = false)
        compose.waitUntil(10000) { writes.any { it.first == "/processing/thoughts/7/force" } }
        compose.waitUntil(10000) { compose.onAllNodesWithText("Force action").fetchSemanticsNodes().isEmpty() }
        waitForReview()
        compose.onNodeWithText("Back to the Void").performTouchInput { click() }
        val forced = writes.filter { it.first == "/processing/thoughts/7/force" }
        assertEquals(1, forced.size)
        assertEquals("c".repeat(64), forced.single().second.getString("source_revision"))
        assertEquals(setOf("/sync/operations", "/processing/thoughts/7/force"), writes.map { it.first }.toSet())
    }
}
