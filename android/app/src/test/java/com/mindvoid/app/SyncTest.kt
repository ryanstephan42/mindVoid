package com.mindvoid.app

import android.app.Application
import androidx.test.core.app.ApplicationProvider
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.util.UUID

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28], application = Application::class)
class SyncTest {
    private val context get() = ApplicationProvider.getApplicationContext<Application>()
    private val identity = "24c06099-1b9c-4f12-b06f-eed4a3804042"

    private fun store(): Store = Store(context, "test-${UUID.randomUUID()}.db")

    @Test
    fun actionIndicatorBelongsOnlyToItsUnchangedSyncedCreation() {
        store().use { db ->
            val copy = remote()
            db.bindIdentity(snapshot(copy)); db.acceptSnapshot(snapshot(copy))
            val response = actionResponse(copy, status = "proposed", completed = false)
            db.saveProposals(response)
            val state = thoughtActionState(db.list().single(), response)
            assertEquals(ThoughtActionMark.Recommended, thoughtActionMark(state, thoughtActionRecord(state, response)))
            db.save(db.list().single().id, "", "Unsynced edit", false)
            assertNull(thoughtActionState(db.list().single(), response))
        }
        store().use { db ->
            val copy = remote()
            db.bindIdentity(snapshot(copy)); db.acceptSnapshot(snapshot(copy))
            val response = actionResponse(copy)
            db.saveProposals(response)
            db.acceptSnapshot(snapshot(remote().put("created_at", "2026-11-25T00:00:00Z")))
            assertNull(thoughtActionState(db.list().single(), response))
        }
    }

    private fun actionResponse(vararg copies: JSONObject, status: String = "done", completed: Boolean = true): JSONObject {
        val states = JSONArray()
        val records = JSONArray()
        copies.forEach { copy ->
            val source = captureFields(copy).put("created_at", copy.getString("created_at"))
            val id = "job-${copy.getLong("id")}"
            states.put(JSONObject().put("thought_id", copy.getLong("id")).put("source_revision", "c".repeat(64))
                .put("source", source).put("status", status).put("completed", completed).put("job_id", id))
            records.put(JSONObject().put("id", id).put("thought_id", copy.getLong("id"))
                .put("source_revision", "c".repeat(64)).put("proposal_hash", "d".repeat(64)).put("status", status)
                .put("source", source).put("task", JSONObject()).put("action", JSONObject()
                    .put("kind", "family_task").put("title", "Synthetic task").put("description", "Synthetic action")))
        }
        return JSONObject().put("proposals", records).put("thought_states", states)
    }

    @Test
    fun scheduledOrUncertainNoticeDoesNotOfferCompletedTrash() {
        val state = JSONObject().put("status", "done").put("completed", false)
        val record = JSONObject().put("notice_status", "queued")
        assertEquals(ThoughtActionMark.Processing, thoughtActionMark(state, record))
        record.put("notice_status", "uncertain")
        assertEquals(ThoughtActionMark.Error, thoughtActionMark(state, record))
        record.put("notice_status", "done"); state.put("completed", true)
        assertEquals(ThoughtActionMark.Completed, thoughtActionMark(state, record))
    }

    @Test
    fun completedRemovalPersistsAsOneGuardedBatchNotIndividualDeletes() {
        val name = "cleanup-${UUID.randomUUID()}.db"
        val copy = remote()
        var db = Store(context, name)
        db.bindIdentity(snapshot(copy)); db.acceptSnapshot(snapshot(copy)); db.saveProposals(actionResponse(copy))
        val original = db.list().single()
        db.queueCompletedRemoval(listOf(original to thoughtActionState(original, JSONObject(db.metadata("proposals")!!))!!))
        val pending = db.pendingCompletedCleanup()!!
        assertNull(db.nextOperation())
        db.close()
        db = Store(context, name)
        try {
            assertEquals(pending.toString(), db.pendingCompletedCleanup().toString())
            assertTrue(db.list().single().deleted)
            val replacement = remote(content = "A new thought", revision = "b".repeat(64))
                .put("created_at", "2026-11-25T00:00:00Z")
            db.acceptSnapshot(snapshot(replacement))
            assertEquals(original.base!!.getString("created_at"), db.list().single().base!!.getString("created_at"))
            assertThrows(IllegalStateException::class.java) {
                db.acknowledgeCompletedCleanup(pending, JSONObject().put("deleted_ids", JSONArray().put(99)))
            }
            assertTrue(db.list().single().deleted)
            db.acknowledgeCompletedCleanup(pending, JSONObject().put("deleted_ids", JSONArray().put(7)))
            db.acceptSnapshot(snapshot(replacement))
            assertNull(db.pendingCompletedCleanup())
            assertEquals("A new thought", db.list().single().local.getString("content"))
            assertNotEquals(original.id, db.list().single().id)
        } finally { db.close() }
    }

    @Test
    fun staleCompletedSelectionDoesNotTombstoneAnyThought() {
        store().use { db ->
            val first = remote()
            val second = remote(8, "Second")
            db.bindIdentity(snapshot(first, second)); db.acceptSnapshot(snapshot(first, second))
            val response = actionResponse(first, second)
            db.saveProposals(response)
            val selected = db.list().map { it to thoughtActionState(it, response)!! }
            db.acceptSnapshot(snapshot(first, remote(8, "Second", "b".repeat(64))))
            assertThrows(IllegalStateException::class.java) { db.queueCompletedRemoval(selected) }
            assertTrue(db.list().none { it.deleted })
            assertNull(db.pendingCompletedCleanup())
        }
    }

    @Test
    fun rejectedAtomicCleanupRestoresTheWholeSelectionBeforeImportingEdits() {
        val server = MockWebServer()
        val first = remote()
        val second = remote(8, "Second")
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse = when (request.path) {
                "/sync/snapshot" -> MockResponse().setBody(snapshot(first,
                    remote(8, "Edited on server", "b".repeat(64))).toString())
                "/processing/proposals" -> MockResponse().setBody(actionResponse(first, second).toString())
                "/processing/completed/cleanup" -> MockResponse().setResponseCode(409)
                    .setBody(JSONObject().put("detail", JSONObject().put("code", "cleanup_changed")).toString())
                else -> error("Unexpected individual request: ${request.path}")
            }
        }
        server.start()
        try {
            store().use { db ->
                db.bindIdentity(snapshot(first, second)); db.acceptSnapshot(snapshot(first, second))
                val response = actionResponse(first, second)
                db.saveProposals(response)
                db.queueCompletedRemoval(db.list().map { it to thoughtActionState(it, response)!! })
                assertThrows(HttpFailure::class.java) {
                    SyncEngine(db, Api(Connection(server.url("/").toString().trimEnd('/'), null))).run()
                }
                assertTrue(db.list().none { it.deleted })
                assertNull(db.pendingCompletedCleanup())
                assertEquals("Edited on server", db.list().first { it.serverId == 8L }.local.getString("content"))
                assertNull(thoughtActionState(db.list().first { it.serverId == 8L }, response))
            }
        } finally { server.shutdown() }
    }

    @Test
    fun cleanupQueuedDuringSnapshotCannotBeReportedAsAlreadySynced() {
        val server = MockWebServer()
        store().use { db ->
            val copy = remote()
            val response = actionResponse(copy)
            db.bindIdentity(snapshot(copy)); db.acceptSnapshot(snapshot(copy)); db.saveProposals(response)
            var reads = 0
            var deleted = false
            server.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse = when (request.path) {
                    "/sync/snapshot" -> {
                        reads++
                        if (reads == 2) {
                            val item = db.list().single()
                            db.queueCompletedRemoval(listOf(item to thoughtActionState(item, response)!!))
                        }
                        MockResponse().setBody((if (deleted) snapshot() else snapshot(copy)).toString())
                    }
                    "/processing/completed/cleanup" -> {
                        deleted = true
                        MockResponse().setBody(JSONObject().put("deleted_ids", JSONArray().put(7)).toString())
                    }
                    else -> error("Unexpected individual request: ${request.path}")
                }
            }
            server.start()
            try {
                val engine = SyncEngine(db, Api(Connection(server.url("/").toString().trimEnd('/'), null)))
                assertFalse(engine.run())
                assertNotNull(db.pendingCompletedCleanup())
                assertFalse(db.finishSync("Synced too early"))
                assertFalse(db.metadata("status")!!.startsWith("Synced"))
                assertTrue(engine.run())
                assertTrue(db.list().isEmpty())
                assertNull(db.pendingCompletedCleanup())
            } finally { server.shutdown() }
        }
    }

    @Test
    fun automaticApprovalEpochIsCapturedOnlyForNewThoughtsAfterOptIn() {
        store().use { db ->
            db.bindIdentity(snapshot())
            db.save(null, "", "Existing offline backlog", false)
            db.saveAutoApproval(JSONObject().put("enabled", true).put("effective", true)
                .put("revision", 1).put("configuration_hash", "a".repeat(64)))
            db.save(null, "", "Future capture", false)
            val future = db.nextOperation()!!
            assertEquals(1, future.payload.getLong("approval_policy_revision"))
            db.acknowledge(future, JSONObject().put("thought", remote().put("content", "Future capture")))
            assertFalse(db.nextOperation()!!.payload.has("approval_policy_revision"))
        }
    }

    @Test
    fun proposalApprovalRequiresMatchingSyncedThoughtWithoutPendingChanges() {
        store().use { db ->
            val copy = remote()
            db.bindIdentity(snapshot(copy))
            db.acceptSnapshot(snapshot(copy))
            val item = db.list().single()
            val proposal = JSONObject().put("thought_id", 7)
                .put("source", JSONObject().put("title", JSONObject.NULL).put("content", "Server")
                    .put("created_at", copy.getString("created_at")).put("needs_action", false))
            assertTrue(proposalMatchesLocal(proposal, item))
            db.save(item.id, "", "Unsynced edit", false)
            assertFalse(proposalMatchesLocal(proposal, db.list().single()))
            assertFalse(proposalMatchesLocal(proposal, null))
        }
    }

    @Test
    fun malformedProposalResponseDoesNotReplaceLastSavedReview() {
        store().use { db ->
            val valid = JSONObject().put("proposals", JSONArray())
            db.saveProposals(valid)
            assertThrows(IllegalStateException::class.java) { db.saveProposals(JSONObject()) }
            assertEquals(valid.toString(), db.metadata("proposals"))
        }
    }

    @Test
    fun incompleteActionCannotReplaceSavedReviewOrCrashItsRenderer() {
        store().use { db ->
            val valid = JSONObject().put("proposals", JSONArray())
            db.saveProposals(valid)
            val bad = JSONObject().put("id", "test-action").put("thought_id", 7)
                .put("source_revision", "a".repeat(64)).put("status", "proposed")
                .put("action", JSONObject().put("kind", "calendar_event")
                    .put("title", "Synthetic event").put("description", "Test"))
            assertThrows(org.json.JSONException::class.java) {
                db.saveProposals(JSONObject().put("proposals", JSONArray().put(bad)))
            }
            assertEquals(valid.toString(), db.metadata("proposals"))
        }
    }

    @Test
    fun syncFetchesWorkerAttentionWithoutLosingCapturedData() {
        val server = MockWebServer()
        val map = snapshot(remote()).put("capabilities", JSONArray()
            .put("thought_positions").put("thought_proposals").put("action_proposals"))
        server.enqueue(MockResponse().setBody(map.toString()))
        server.enqueue(MockResponse().setBody(map.toString()))
        server.enqueue(MockResponse().setBody(JSONObject().put("proposals", JSONArray()).toString()))
        server.enqueue(MockResponse().setBody(JSONObject().put("worker", JSONObject()
            .put("status", "failed").put("recent", true).put("error", "Server attention needed")).toString()))
        server.start()
        try {
            store().use { db ->
                assertTrue(SyncEngine(db, Api(Connection(server.url("/").toString().trimEnd('/'), null))).run())
                assertEquals("Server", db.list().single().local.getString("content"))
                assertEquals("failed", JSONObject(db.metadata("processing_status")!!).getJSONObject("worker").getString("status"))
            }
        } finally { server.shutdown() }
    }

    private fun remote(id: Long = 7, content: String = "Server", revision: String = "a".repeat(64)): JSONObject =
        JSONObject().put("id", id).put("title", JSONObject.NULL).put("content", content)
            .put("needs_action", false).put("revision", revision)
            .put("created_at", "2026-11-24T00:00:00+00:00")
            .put("x_pos", 42).put("y_pos", 24).put("is_group", true).put("is_locked", true)

    private fun snapshot(vararg thoughts: JSONObject): JSONObject = JSONObject()
        .put("protocol", 1).put("server_id", identity).put("thoughts", JSONArray(thoughts.toList()))
        .put("capabilities", JSONArray().put("thought_positions"))
        .put("links", JSONArray().put(JSONObject().put("id", 3).put("source_id", 7).put("target_id", 8)))
        .put("drawings", JSONArray().put(JSONObject().put("id", 2).put("type", "freehand").put("points", "[[1,2]]")))

    @Test
    fun offlineCaptureSurvivesReopenAndQueuedRequestIsImmutableDuringEdit() {
        val name = "durable-${UUID.randomUUID()}.db"
        var db = Store(context, name)
        val id = db.save(null, "Offline", "First", true)
        db.bindIdentity(snapshot())
        val pending = db.nextOperation()!!
        db.save(id, "Changed offline", "Second", false)
        db.close()
        db = Store(context, name)
        try {
            assertEquals("Second", db.list().single().local.getString("content"))
            assertEquals(pending.payload.toString(), db.nextOperation()!!.payload.toString())
            db.acknowledge(pending, JSONObject().put("thought", remote(content = "First")))
            assertEquals("Second", db.list().single().local.getString("content"))
            assertTrue(db.list().single().dirty)
            val update = db.nextOperation()!!
            assertEquals("update", update.payload.getString("kind"))
            assertEquals("Second", update.payload.getJSONObject("fields").getString("content"))
            assertEquals("a".repeat(64), update.payload.getString("base_revision"))
            db.acknowledge(update, JSONObject().put("thought", remote(content = "Second", revision = "b".repeat(64))))
            assertFalse(db.list().single().dirty)
        } finally { db.close() }
    }

    @Test
    fun deletionDuringLostCreateResponseFirstReplaysCreateThenDeletes() {
        store().use { db ->
            db.bindIdentity(snapshot())
            val id = db.save(null, "", "Captured", false)
            val create = db.nextOperation()!!
            db.delete(id)
            assertEquals(create.id, db.nextOperation()!!.id)
            db.acknowledge(create, JSONObject().put("thought", remote(content = "Captured")))
            val delete = db.nextOperation()!!
            assertEquals("delete", delete.payload.getString("kind"))
            assertFalse(delete.payload.has("fields"))
            db.acknowledge(delete, JSONObject().put("thought", JSONObject.NULL))
            assertTrue(db.list().isEmpty())
        }
    }

    @Test
    fun malformedAcknowledgementDoesNotDeleteLocalCaptureOrOutbox() {
        store().use { db ->
            db.bindIdentity(snapshot())
            db.save(null, "", "Keep me", false)
            val operation = db.nextOperation()!!
            for (bad in listOf(JSONObject(), JSONObject().put("thought", JSONObject.NULL),
                JSONObject().put("thought", JSONObject().put("id", 7)))) {
                assertThrows(Exception::class.java) { db.acknowledge(operation, bad) }
                assertEquals("Keep me", db.list().single().local.getString("content"))
                assertEquals(operation.id, db.nextOperation()!!.id)
            }
        }
    }

    @Test
    fun malformedConflictCannotBeMistakenForRemoteDeletion() {
        val server = MockWebServer()
        server.enqueue(MockResponse().setBody(snapshot(remote()).toString()))
        server.enqueue(MockResponse().setResponseCode(409).setBody(
            JSONObject().put("detail", JSONObject().put("code", "conflict")).toString()))
        server.enqueue(MockResponse().setBody(snapshot(remote()).toString()))
        server.start()
        try {
            store().use { db ->
                db.bindIdentity(snapshot(remote()))
                db.acceptSnapshot(snapshot(remote()))
                db.save(db.list().single().id, "", "Keep local", false)
                val operation = db.nextOperation()!!
                assertThrows(IllegalStateException::class.java) {
                    SyncEngine(db, Api(Connection(server.url("/").toString().trimEnd('/'), null))).run()
                }
                assertEquals("Keep local", db.list().single().local.getString("content"))
                assertNull(db.list().single().conflict)
                assertEquals(operation.id, db.nextOperation()!!.id)
            }
        } finally { server.shutdown() }
    }

    @Test
    fun conflictRetainsBothCopiesAndResolutionRetriesAgainstRemoteRevision() {
        store().use { db ->
            db.bindIdentity(snapshot(remote()))
            db.acceptSnapshot(snapshot(remote()))
            val id = db.list().single().id
            db.save(id, "Phone title", "Phone copy", true)
            val operation = db.nextOperation()!!
            val changed = remote(content = "Web copy", revision = "b".repeat(64))
            db.conflict(operation, changed)
            db.acceptSnapshot(snapshot(changed))
            assertEquals("Phone copy", db.list().single().local.getString("content"))
            assertEquals("Web copy", JSONObject(db.list().single().conflict!!).getString("content"))
            assertNull(db.nextOperation())
            db.resolve(id, true)
            val retry = db.nextOperation()!!
            assertNotEquals(operation.id, retry.id)
            assertEquals("b".repeat(64), retry.payload.getString("base_revision"))
            assertEquals(setOf("title", "content", "needs_action"),
                retry.payload.getJSONObject("fields").keys().asSequence().toSet())
            db.conflict(retry, changed)
            db.resolve(id, false)
            assertEquals("Web copy", db.list().single().local.getString("content"))
            assertFalse(db.list().single().dirty)
            assertEquals(42, db.list().single().base!!.getInt("x_pos"))
            assertTrue(db.export().contains("freehand"))
        }
    }

    @Test
    fun remoteDeletionDoesNotDiscardOfflineEditAndKeepPhoneRecreatesIt() {
        store().use { db ->
            db.bindIdentity(snapshot(remote()))
            db.acceptSnapshot(snapshot(remote()))
            val id = db.list().single().id
            db.save(id, "", "Offline copy", false)
            db.acceptSnapshot(snapshot())
            assertEquals("Offline copy", db.list().single().local.getString("content"))
            db.conflict(db.nextOperation()!!, null)
            db.resolve(id, true)
            assertEquals("create", db.nextOperation()!!.payload.getString("kind"))
        }
    }

    @Test
    fun reusedLegacyServerIdCannotMakeKeepPhoneOverwriteAnotherThought() {
        store().use { db ->
            db.bindIdentity(snapshot(remote()))
            db.acceptSnapshot(snapshot(remote()))
            val id = db.list().single().id
            db.save(id, "", "Old thought edited offline", false)
            val replacement = remote(content = "Different new thought", revision = "b".repeat(64))
                .put("created_at", "2026-11-24T01:00:00+00:00")
            db.conflict(db.nextOperation()!!, replacement)
            db.resolve(id, true)
            assertEquals("create", db.nextOperation()!!.payload.getString("kind"))
            assertEquals("Old thought edited offline", db.list().single().local.getString("content"))
            db.acceptSnapshot(snapshot(replacement))
            assertEquals(2, db.list().size)
            assertTrue(db.list().any { it.local.getString("content") == "Different new thought" && !it.dirty })
        }
    }

    @Test
    fun identityChangeStopsSyncWithoutChangingLocalData() {
        store().use { db ->
            db.bindIdentity(snapshot())
            db.save(null, "", "Keep me", true)
            assertThrows(IllegalStateException::class.java) {
                db.bindIdentity(snapshot().put("server_id", UUID.randomUUID().toString()))
            }
            assertEquals("Keep me", db.list().single().local.getString("content"))
            assertEquals(identity, db.metadata("server_id"))
        }
    }

    @Test
    fun snapshotWhileEditorIsOpenCannotSilentlyOverwriteNewerServerCopy() {
        store().use { db ->
            db.bindIdentity(snapshot(remote()))
            db.acceptSnapshot(snapshot(remote()))
            val editor = db.list().single()
            db.acceptSnapshot(snapshot(remote(content = "New web copy", revision = "b".repeat(64))))
            db.save(editor.id, "", "Editor copy", true, expected = editor)
            assertEquals("Editor copy", db.list().single().local.getString("content"))
            assertEquals("New web copy", JSONObject(db.list().single().conflict!!).getString("content"))
            assertNull(db.nextOperation())
        }
    }

    @Test
    fun remoteDeletionWhileEditingRetainsSavedEditForExplicitRecreation() {
        store().use { db ->
            db.bindIdentity(snapshot(remote()))
            db.acceptSnapshot(snapshot(remote()))
            val editor = db.list().single()
            db.acceptSnapshot(snapshot())
            assertTrue(db.list().isEmpty())
            db.save(editor.id, "", "Editor copy", false, expected = editor)
            assertEquals("null", db.list().single().conflict)
            assertEquals("Editor copy", db.list().single().local.getString("content"))
            db.resolve(editor.id, true)
            assertEquals("create", db.nextOperation()!!.payload.getString("kind"))
        }
    }

    @Test
    fun reconnectReplaysLostResponseBeforeImportingServerCopyWithoutDuplicates() {
        val server = MockWebServer()
        var saved: JSONObject? = null
        var receipt: JSONObject? = null
        var creates = 0
        var firstResponseLost = true
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                if (request.path == "/sync/snapshot") return MockResponse().setBody(
                    (saved?.let { snapshot(it) } ?: snapshot()).toString())
                val payload = JSONObject(request.body.readUtf8())
                assertEquals("/sync/operations", request.path)
                assertEquals("create", payload.getString("kind"))
                if (receipt == null) {
                    creates++
                    saved = remote(content = payload.getJSONObject("fields").getString("content"))
                    receipt = JSONObject().put("thought", saved)
                }
                if (firstResponseLost) {
                    firstResponseLost = false
                    return MockResponse().setResponseCode(503).setBody(
                        JSONObject().put("detail", "Accepted but response unavailable").toString())
                }
                return MockResponse().setBody(receipt.toString())
            }
        }
        server.start()
        val name = "reconnect-${UUID.randomUUID()}.db"
        var db = Store(context, name)
        try {
            db.save(null, "Offline", "Captured without a connection", true)
            val api = Api(Connection(server.url("/").toString().trimEnd('/'), null))
            assertThrows(HttpFailure::class.java) { SyncEngine(db, api).run() }
            val operation = db.nextOperation()!!
            db.close()
            db = Store(context, name)
            assertEquals(operation.id, db.nextOperation()!!.id)
            assertTrue(SyncEngine(db, api).run())
            assertEquals(1, creates)
            assertEquals(1, db.list().size)
            assertFalse(db.list().single().dirty)
            assertEquals("Captured without a connection", db.list().single().local.getString("content"))
        } finally { db.close(); server.shutdown() }
    }

    @Test
    fun urlValidationSupportsPhysicalServerPrefixWithoutEmbeddedCredentials() {
        assertEquals("https://void.example.com/api", Api.normalizeUrl(" https://void.example.com/api/ "))
        assertThrows(IllegalArgumentException::class.java) { Api.normalizeUrl("https://user:secret@example.com") }
        assertThrows(IllegalArgumentException::class.java) { Api.normalizeUrl("https://example.com?token=secret") }
    }

    @Test
    fun offlinePositionAndEditsSurviveReopenDuringUnacknowledgedCreate() {
        val name = "spatial-${UUID.randomUUID()}.db"
        var db = Store(context, name)
        db.bindIdentity(snapshot())
        val id = db.save(null, "", "Floating", false, position = ThoughtPosition(120.0, 80.0))
        val create = db.nextOperation()!!
        db.move(db.list().single(), ThoughtPosition(230.0, -110.0))
        db.save(id, "", "Edited while moving", true)
        db.close()
        db = Store(context, name)
        try {
            assertEquals(ThoughtPosition(230.0, -110.0), db.list().single().position)
            assertEquals(create.id, db.nextOperation()!!.id)
            assertEquals(120.0, create.payload.getJSONObject("fields").getDouble("x_pos"), 0.0)
            val accepted = remote(content = "Floating").put("is_locked", false).put("x_pos", 120).put("y_pos", 80)
            db.acknowledge(create, JSONObject().put("thought", accepted))
            val update = db.nextOperation()!!
            assertEquals("Edited while moving", update.payload.getJSONObject("fields").getString("content"))
            assertTrue(update.payload.getJSONObject("fields").getBoolean("needs_action"))
            assertEquals(-110.0, update.payload.getJSONObject("fields").getDouble("y_pos"), 0.0)
            db.acknowledge(update, JSONObject().put("thought", accepted.put("x_pos", 230).put("y_pos", -110)
                .put("content", "Edited while moving").put("needs_action", true).put("revision", "b".repeat(64))))
            assertEquals(ThoughtPosition(230.0, -110.0), db.list().single().position)
            assertFalse(db.list().single().dirty)
        } finally { db.close() }
    }

    @Test
    fun snapshotDuringDragKeepsLocalPositionAsAnExplicitConflict() {
        store().use { db ->
            val original = remote().put("is_locked", false)
            db.bindIdentity(snapshot(original)); db.acceptSnapshot(snapshot(original))
            val dragging = db.list().single()
            val changed = remote(content = "Web copy").put("revision", "b".repeat(64))
                .put("is_locked", false).put("x_pos", 900).put("y_pos", 500)
            db.acceptSnapshot(snapshot(changed))
            db.move(dragging, ThoughtPosition(-200.0, 310.0))
            assertEquals(ThoughtPosition(-200.0, 310.0), db.list().single().position)
            assertNotNull(db.list().single().conflict)
            assertNull(db.nextOperation())
            db.resolve(dragging.id, true)
            val retry = db.nextOperation()!!
            assertEquals("b".repeat(64), retry.payload.getString("base_revision"))
            assertEquals(-200.0, retry.payload.getJSONObject("fields").getDouble("x_pos"), 0.0)
            assertEquals("Web copy", retry.payload.getJSONObject("fields").getString("content"))
        }
    }

    @Test
    fun lockedThoughtStaysInPlaceAndConflictResolutionCanKeepTextOnly() {
        store().use { db ->
            db.bindIdentity(snapshot(remote())); db.acceptSnapshot(snapshot(remote()))
            val locked = db.list().single()
            assertThrows(IllegalStateException::class.java) { db.move(locked, ThoughtPosition(1.0, 2.0)) }
            assertEquals(ThoughtPosition(42.0, 24.0), db.list().single().position)
            db.save(locked.id, "", "Keep text", false)
            assertFalse(db.nextOperation()!!.payload.getJSONObject("fields").has("x_pos"))
        }
        store().use { db ->
            val original = remote().put("is_locked", false)
            db.bindIdentity(snapshot(original)); db.acceptSnapshot(snapshot(original))
            val moving = db.list().single()
            db.move(moving, ThoughtPosition(100.0, 200.0))
            db.save(moving.id, "", "Keep phone text", false)
            val remoteLocked = remote().put("x_pos", 400).put("y_pos", 500).put("revision", "b".repeat(64))
            db.conflict(db.nextOperation()!!, remoteLocked)
            db.resolve(moving.id, true)
            assertEquals(ThoughtPosition(400.0, 500.0), db.list().single().position)
            assertEquals("Keep phone text", db.list().single().local.getString("content"))
            assertFalse(db.nextOperation()!!.payload.getJSONObject("fields").has("x_pos"))
        }
    }

    @Test
    fun oldServerCannotSilentlyDiscardAQueuedPosition() {
        val server = MockWebServer()
        server.enqueue(MockResponse().setBody(snapshot().apply { remove("capabilities") }.toString()))
        server.start()
        try {
            store().use { db ->
                db.save(null, "", "Local position", false, position = ThoughtPosition(-30.0, 70.0))
                assertThrows(IllegalStateException::class.java) {
                    SyncEngine(db, Api(Connection(server.url("/").toString().trimEnd('/'), null))).run()
                }
                assertEquals(1, server.requestCount)
                assertEquals(ThoughtPosition(-30.0, 70.0), db.list().single().position)
                assertNotNull(db.nextOperation())
            }
        } finally { server.shutdown() }
    }

    @Test
    fun pinchZoomKeepsItsWorldAnchorAndPanUsesScreenPixels() {
        val view = VoidCamera(ThoughtPosition(-120.0, 300.0), .8f)
        val size = Size(1080f, 1920f)
        val anchor = Offset(300f, 550f)
        val point = view.world(anchor, size, 3f)
        val next = view.transform(Offset(90f, -60f), 1.6f, anchor, size, 3f)
        val screen = next.screen(point, size, 3f)
        assertEquals(390f, screen.x, .001f); assertEquals(490f, screen.y, .001f)
        assertEquals(next, VoidCamera.parse(next.json()))
    }

    @Test
    fun fitIncludesThoughtExtentsWithoutRewritingPersistedCoordinates() {
        store().use { db ->
            db.save(null, "", "Left", false, position = ThoughtPosition(-500.0, -200.0))
            db.save(null, "", "Right", false, position = ThoughtPosition(900.0, 800.0))
            val items = db.list()
            val dimensions = items.associate { it.id to Size(200f, 70f) }
            val size = Size(1080f, 1920f)
            val view = fitVoid(items, dimensions, size, 3f)
            for (item in items) {
                val start = view.screen(item.position, size, 3f)
                val end = view.screen(ThoughtPosition(item.position.x + 200, item.position.y + 70), size, 3f)
                assertTrue(start.x >= 0 && start.y >= 0 && end.x <= size.width && end.y <= size.height)
            }
            assertEquals(ThoughtPosition(-500.0, -200.0), items.last().position)
        }
    }
}
