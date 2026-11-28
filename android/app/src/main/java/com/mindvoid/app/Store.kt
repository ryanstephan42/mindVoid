package com.mindvoid.app

import android.content.ContentValues
import android.content.Context
import android.database.Cursor
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONObject
import java.io.Closeable
import java.util.UUID

data class InboxItem(
    val id: String,
    val serverId: Long?,
    val local: JSONObject,
    val base: JSONObject?,
    val deleted: Boolean,
    val generation: Long,
    val dirty: Boolean,
    val conflict: String?
)

data class PendingOperation(
    val id: String,
    val itemId: String,
    val generation: Long,
    val payload: JSONObject
)

fun captureFields(data: JSONObject): JSONObject = JSONObject()
    .put("title", data.opt("title") ?: JSONObject.NULL)
    .put("content", data.getString("content"))
    .put("needs_action", data.optBoolean("needs_action"))

fun operationFields(data: JSONObject): JSONObject = captureFields(data).apply {
    check(data.has("x_pos") == data.has("y_pos")) { "Incomplete local thought position" }
    if (data.has("x_pos") && data.has("y_pos")) {
        put("x_pos", data.getDouble("x_pos"))
        put("y_pos", data.getDouble("y_pos"))
    }
}

class Store(context: Context, name: String = "inbox.db") : SQLiteOpenHelper(context, name, null, 1), Closeable {
    val changes = MutableStateFlow(0)

    override fun onConfigure(db: SQLiteDatabase) {
        db.setForeignKeyConstraintsEnabled(true)
    }

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL("""
            CREATE TABLE items (
                id TEXT PRIMARY KEY, server_id INTEGER UNIQUE, local TEXT NOT NULL, base TEXT,
                deleted INTEGER NOT NULL DEFAULT 0, generation INTEGER NOT NULL DEFAULT 1,
                dirty INTEGER NOT NULL DEFAULT 1, conflict TEXT
            )
        """.trimIndent())
        db.execSQL("""
            CREATE TABLE operations (
                id TEXT PRIMARY KEY, item_id TEXT NOT NULL UNIQUE REFERENCES items(id) ON DELETE CASCADE,
                generation INTEGER NOT NULL, payload TEXT NOT NULL
            )
        """.trimIndent())
        db.execSQL("CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        error("Unsupported inbox schema upgrade: $oldVersion to $newVersion")
    }

    private fun Cursor.item(): InboxItem = InboxItem(
        getString(getColumnIndexOrThrow("id")),
        getColumnIndexOrThrow("server_id").let { if (isNull(it)) null else getLong(it) },
        JSONObject(getString(getColumnIndexOrThrow("local"))),
        getColumnIndexOrThrow("base").let { if (isNull(it)) null else JSONObject(getString(it)) },
        getInt(getColumnIndexOrThrow("deleted")) != 0,
        getLong(getColumnIndexOrThrow("generation")),
        getInt(getColumnIndexOrThrow("dirty")) != 0,
        getColumnIndexOrThrow("conflict").let { if (isNull(it)) null else getString(it) }
    )

    @Synchronized
    fun list(): List<InboxItem> = readableDatabase.rawQuery(
        "SELECT * FROM items ORDER BY rowid DESC", null
    ).use { cursor -> buildList { while (cursor.moveToNext()) add(cursor.item()) } }

    private fun findItem(id: String): InboxItem? = readableDatabase.rawQuery(
        "SELECT * FROM items WHERE id=?", arrayOf(id)
    ).use { cursor -> if (cursor.moveToFirst()) cursor.item() else null }

    private fun item(id: String): InboxItem = findItem(id) ?: error("Item no longer exists")

    private fun <T> transaction(action: (SQLiteDatabase) -> T): T {
        val db = writableDatabase
        db.beginTransaction()
        try {
            val result = action(db)
            db.setTransactionSuccessful()
            return result
        } finally {
            db.endTransaction()
            changes.value += 1
        }
    }

    @Synchronized
    fun save(id: String?, title: String, content: String, action: Boolean, expected: InboxItem? = null,
             position: ThoughtPosition? = null): String {
        require(content.isNotBlank() && content.length <= 10000 && title.length <= 200)
        return transaction { db ->
            val localId = id ?: UUID.randomUUID().toString()
            val previous = id?.let { findItem(it) ?: expected }
            val fields = previous?.local?.let { JSONObject(it.toString()) } ?: JSONObject()
            fields.put("title", title.ifBlank { null } ?: JSONObject.NULL)
                .put("content", content).put("needs_action", action)
            if (position != null) {
                require(id == null) { "Use move to change an existing thought's position" }
                fields.put("x_pos", position.x).put("y_pos", position.y)
            }
            val values = ContentValues().apply {
                put("local", fields.toString())
                put("dirty", 1)
            }
            if (id == null) {
                metadata("auto_approval")?.let(::JSONObject)?.let { policy ->
                    if (policy.getBoolean("effective")) fields.put("approval_policy_revision", policy.getLong("revision"))
                }
                values.put("local", fields.toString())
                values.put("id", localId)
                db.insertOrThrow("items", null, values)
            } else {
                val current = findItem(id)
                if (current == null) {
                    check(expected != null && expected.serverId != null) { "Item no longer exists" }
                    values.put("id", id)
                    values.put("server_id", expected.serverId)
                    values.put("base", expected.base!!.toString())
                    values.put("conflict", "null")
                    db.insertOrThrow("items", null, values)
                } else {
                    check(!current.deleted) { "Cannot edit a pending deletion" }
                    values.put("generation", current.generation + 1)
                    if (expected != null && expected.base?.optString("revision") != current.base?.optString("revision")) {
                        values.put("conflict", current.base?.toString() ?: "null")
                    }
                    check(db.update("items", values, "id=?", arrayOf(id)) == 1)
                }
            }
            localId
        }
    }

    @Synchronized
    fun move(expected: InboxItem, position: ThoughtPosition) = transaction { db ->
        val current = findItem(expected.id)
        check(current?.deleted != true) { "Cannot move a pending removal" }
        check(current?.base?.optBoolean("is_locked") != true) { "This thought's position is locked" }
        val fields = JSONObject((current ?: expected).local.toString())
            .put("x_pos", position.x).put("y_pos", position.y)
        val values = ContentValues().apply {
            put("local", fields.toString()); put("dirty", 1)
            put("generation", (current ?: expected).generation + 1)
        }
        if (current == null) {
            check(expected.serverId != null) { "Thought no longer exists" }
            values.put("id", expected.id); values.put("server_id", expected.serverId)
            values.put("base", expected.base!!.toString()); values.put("conflict", "null")
            db.insertOrThrow("items", null, values)
        } else {
            if (expected.base?.optString("revision") != current.base?.optString("revision")) {
                values.put("conflict", current.base?.toString() ?: "null")
            }
            db.update("items", values, "id=?", arrayOf(current.id))
        }
    }

    @Synchronized
    fun delete(id: String) = transaction { db ->
        val current = item(id)
        val values = ContentValues().apply {
            put("deleted", 1)
            put("dirty", 1)
            put("generation", current.generation + 1)
        }
        db.update("items", values, "id=?", arrayOf(id))
    }

    @Synchronized
    fun metadata(key: String): String? = readableDatabase.rawQuery(
        "SELECT value FROM metadata WHERE key=?", arrayOf(key)
    ).use { if (it.moveToFirst()) it.getString(0) else null }

    private fun putMetadata(db: SQLiteDatabase, key: String, value: String) {
        db.insertWithOnConflict("metadata", null, ContentValues().apply {
            put("key", key); put("value", value)
        }, SQLiteDatabase.CONFLICT_REPLACE)
    }

    @Synchronized
    fun status(message: String) = transaction { putMetadata(it, "status", message) }

    @Synchronized
    fun saveCamera(camera: VoidCamera) = transaction { putMetadata(it, "camera", camera.json()) }

    @Synchronized
    fun bindIdentity(snapshot: JSONObject) = transaction { db ->
        check(snapshot.getInt("protocol") == 1) { "Unsupported server sync protocol" }
        val identity = snapshot.getString("server_id")
        UUID.fromString(identity)
        val previous = metadata("server_id")
        check(previous == null || previous == identity) {
            "Server database identity changed. Sync stopped to protect local items; export/reconcile before reinstalling."
        }
        putMetadata(db, "server_id", identity)
    }

    @Synchronized
    fun acceptSnapshot(snapshot: JSONObject) = transaction { db ->
        check(snapshot.getInt("protocol") == 1 && metadata("server_id") == snapshot.getString("server_id")) {
            "Server identity/protocol changed during sync"
        }
        val thoughts = snapshot.getJSONArray("thoughts")
        val remoteIds = mutableSetOf<Long>()
        for (index in 0 until thoughts.length()) {
            val remote = thoughts.getJSONObject(index)
            val serverId = remote.getLong("id")
            check(serverId > 0 && remote.getString("revision").length == 64 && remote.has("created_at")) {
                "Invalid thought ID/revision in server snapshot"
            }
            remoteIds.add(serverId)
            val existing = db.rawQuery("SELECT * FROM items WHERE server_id=?", arrayOf(serverId.toString()))
                .use { if (it.moveToFirst()) it.item() else null }
            if (existing == null) {
                db.insertOrThrow("items", null, ContentValues().apply {
                    put("id", UUID.randomUUID().toString())
                    put("server_id", serverId)
                    put("base", remote.toString())
                    put("local", captureFields(remote).toString())
                    put("dirty", 0)
                })
            } else if (!existing.dirty && existing.conflict == null) {
                db.update("items", ContentValues().apply {
                    put("base", remote.toString())
                    put("local", captureFields(remote).toString())
                }, "id=?", arrayOf(existing.id))
            }
        }
        for (local in list()) {
            if (local.serverId != null && local.serverId !in remoteIds && !local.dirty && local.conflict == null) {
                db.delete("items", "id=?", arrayOf(local.id))
            }
        }
        // Links/drawings remain read-only; movement sends only intentional thought coordinates.
        putMetadata(db, "map", JSONObject().put("links", snapshot.getJSONArray("links"))
            .put("drawings", snapshot.getJSONArray("drawings")).toString())
    }

    @Synchronized
    fun nextOperation(): PendingOperation? = transaction { db ->
        db.rawQuery("SELECT * FROM operations ORDER BY rowid LIMIT 1", null).use { cursor ->
            if (cursor.moveToFirst()) return@transaction PendingOperation(
                cursor.getString(cursor.getColumnIndexOrThrow("id")),
                cursor.getString(cursor.getColumnIndexOrThrow("item_id")),
                cursor.getLong(cursor.getColumnIndexOrThrow("generation")),
                JSONObject(cursor.getString(cursor.getColumnIndexOrThrow("payload")))
            )
        }
        val identity = metadata("server_id") ?: error("Server is not bound yet")
        for (local in list().filter { it.dirty && it.conflict == null }) {
            if (local.serverId == null && local.deleted) {
                db.delete("items", "id=?", arrayOf(local.id))
                continue
            }
            val operationId = UUID.randomUUID().toString()
            val kind = if (local.serverId == null) "create" else if (local.deleted) "delete" else "update"
            val payload = JSONObject().put("operation_id", operationId).put("server_id", identity).put("kind", kind)
            if (local.serverId != null) {
                payload.put("thought_id", local.serverId).put("base_revision", local.base!!.getString("revision"))
            }
            if (!local.deleted) payload.put("fields", operationFields(local.local))
            if (kind == "create" && local.local.has("approval_policy_revision")) {
                payload.put("approval_policy_revision", local.local.getLong("approval_policy_revision"))
            }
            db.insertOrThrow("operations", null, ContentValues().apply {
                put("id", operationId); put("item_id", local.id)
                put("generation", local.generation); put("payload", payload.toString())
            })
            return@transaction PendingOperation(operationId, local.id, local.generation, payload)
        }
        null
    }

    @Synchronized
    fun acknowledge(operation: PendingOperation, response: JSONObject) = transaction { db ->
        val current = item(operation.itemId)
        check(response.has("thought")) { "Invalid sync acknowledgement: missing thought" }
        val remote = response.optJSONObject("thought")
        val deleting = operation.payload.getString("kind") == "delete"
        check(if (deleting) response.isNull("thought") else remote != null) {
            "Invalid sync acknowledgement for ${operation.payload.getString("kind")}"
        }
        if (remote != null) {
            check(remote.getLong("id") > 0 && remote.getString("revision").length == 64 && remote.has("created_at")) {
                "Invalid sync acknowledgement ID/revision"
            }
            if (operation.payload.has("thought_id")) {
                check(remote.getLong("id") == operation.payload.getLong("thought_id")) {
                    "Acknowledgement refers to a different thought"
                }
            }
        }
        db.delete("operations", "id=?", arrayOf(operation.id))
        if (remote == null) {
            db.delete("items", "id=?", arrayOf(current.id))
        } else {
            val unchanged = current.generation == operation.generation
            db.update("items", ContentValues().apply {
                put("server_id", remote.getLong("id"))
                put("base", remote.toString())
                if (unchanged) {
                    put("local", captureFields(remote).toString())
                    put("dirty", 0)
                } else if (current.local.has("x_pos") &&
                    current.local.getDouble("x_pos") == remote.getDouble("x_pos") &&
                    current.local.getDouble("y_pos") == remote.getDouble("y_pos")) {
                    val fields = JSONObject(current.local.toString())
                    fields.remove("x_pos"); fields.remove("y_pos")
                    put("local", fields.toString())
                }
            }, "id=?", arrayOf(current.id))
        }
    }

    @Synchronized
    fun conflict(operation: PendingOperation, remote: JSONObject?) = transaction { db ->
        db.delete("operations", "id=?", arrayOf(operation.id))
        db.update("items", ContentValues().apply {
            put("conflict", remote?.toString() ?: "null")
        }, "id=?", arrayOf(operation.itemId))
    }

    @Synchronized
    fun resolve(id: String, keepLocal: Boolean) = transaction { db ->
        val current = item(id)
        check(current.conflict != null)
        val remote = if (current.conflict == "null") null else JSONObject(current.conflict)
        val replaced = remote != null && current.base != null &&
            remote.optString("created_at") != current.base.optString("created_at")
        if (!keepLocal || (remote == null && current.deleted)) {
            if (remote == null) {
                db.delete("items", "id=?", arrayOf(id))
            } else {
                db.update("items", ContentValues().apply {
                    put("base", remote.toString()); put("local", captureFields(remote).toString())
                    put("dirty", 0); put("deleted", 0); putNull("conflict")
                }, "id=?", arrayOf(id))
            }
        } else {
            db.update("items", ContentValues().apply {
                if (remote == null || replaced) { putNull("base"); putNull("server_id") }
                else put("base", remote.toString())
                if (!replaced && remote?.optBoolean("is_locked") == true && current.local.has("x_pos")) {
                    val fields = JSONObject(current.local.toString())
                    fields.remove("x_pos"); fields.remove("y_pos")
                    put("local", fields.toString())
                }
                put("dirty", 1); put("generation", current.generation + 1); putNull("conflict")
            }, "id=?", arrayOf(id))
        }
    }

    @Synchronized
    fun saveProposals(response: JSONObject) = transaction { db ->
        val records = response.optJSONArray("proposals") ?: error("Invalid proposal response")
        for (index in 0 until records.length()) {
            val record = records.getJSONObject(index)
            check(record.getString("id").isNotBlank() && record.getLong("thought_id") > 0 &&
                record.getString("source_revision").matches(Regex("[0-9a-f]{64}"))) { "Invalid proposal identity" }
            check(record.getString("status") in setOf("queued", "classifying", "proposed", "approved",
                "preparing", "sending", "done", "failed", "uncertain", "stale", "none", "dismissed")) {
                "Invalid proposal status"
            }
            record.optJSONObject("action")?.let { action ->
                check(action.getString("kind") in setOf("family_task", "calendar_event", "budget_entry",
                    "github_issue", "reminder")) { "Unsupported proposed action" }
                if (action.getString("kind") == "family_task") {
                    check(record.optJSONObject("task") != null) { "Missing family-task payload" }
                }
                action.getString("title"); action.getString("description")
                (if (action.getString("kind") == "family_task") action.optJSONObject("details")
                    else action.getJSONObject("details"))?.let { detail ->
                    when (action.getString("kind")) {
                        "calendar_event" -> {
                            java.time.Instant.parse(detail.getString("start_at"))
                            java.time.Instant.parse(detail.getString("end_at"))
                            java.time.ZoneId.of(detail.getString("timezone"))
                            detail.getString("location")
                        }
                        "budget_entry" -> {
                            detail.getString("amount"); detail.getString("currency")
                            detail.getString("category"); detail.getString("date")
                        }
                        "reminder" -> {
                            java.time.Instant.parse(action.getString("due_at"))
                            java.time.ZoneId.of(detail.getString("timezone"))
                        }
                        "github_issue" -> detail.getString("repository")
                    }
                }
            }
        }
        db.execSQL("INSERT OR REPLACE INTO metadata(key,value) VALUES(?,?)",
            arrayOf("proposals", response.toString()))
        response.optJSONObject("auto_approval")?.let { putAutoApproval(db, it) }
            ?: db.delete("metadata", "key=?", arrayOf("auto_approval"))
        putMetadata(db, "proposal_refresh_error", "")
    }

    private fun putAutoApproval(db: SQLiteDatabase, policy: JSONObject) {
        policy.getBoolean("enabled"); policy.getBoolean("effective")
        check(policy.getLong("revision") >= 0) { "Invalid automatic approval revision" }
        if (!policy.isNull("configuration_hash")) {
            check(policy.getString("configuration_hash").matches(Regex("[0-9a-f]{64}"))) {
                "Invalid automatic approval destinations"
            }
        }
        putMetadata(db, "auto_approval", policy.toString())
    }

    @Synchronized
    fun saveAutoApproval(policy: JSONObject) = transaction { putAutoApproval(it, policy) }

    @Synchronized
    fun proposalRefreshError(message: String) = transaction { putMetadata(it, "proposal_refresh_error", message) }

    @Synchronized
    fun consumeNewProposalPopup(): Boolean {
        val records = metadata("proposals")?.let(::JSONObject)?.optJSONArray("proposals") ?: return false
        val seen = metadata("proposal_popups_seen")?.let(::JSONObject) ?: JSONObject()
        val fresh = (0 until records.length()).map { records.getJSONObject(it) }.filter { record ->
            record.getString("status") == "proposed" &&
                proposalMatchesLocal(record, list().find { it.serverId == record.getLong("thought_id") })
        }.map { record ->
            "${record.getString("id")}:${record.getString("source_revision")}:${record.getString("proposal_hash")}"
        }.filterNot { seen.has(it) }
        if (fresh.isEmpty()) return false
        transaction { db ->
            fresh.forEach { seen.put(it, true) }
            putMetadata(db, "proposal_popups_seen", seen.toString())
        }
        return true
    }

    @Synchronized
    fun saveProcessingStatus(response: JSONObject) = transaction { db ->
        val worker = response.getJSONObject("worker")
        worker.getString("status"); worker.getBoolean("recent")
        response.optJSONObject("backup")?.let { it.getString("status"); it.getBoolean("recent") }
        response.optJSONObject("notices")?.let { it.getString("status"); it.getBoolean("recent") }
        putMetadata(db, "processing_status", response.toString())
    }

    @Synchronized
    fun export(): String = JSONObject().apply {
        put("server_id", metadata("server_id") ?: JSONObject.NULL)
        put("map", metadata("map")?.let(::JSONObject) ?: JSONObject.NULL)
        put("items", org.json.JSONArray().apply {
            list().forEach { item -> put(JSONObject().apply {
                put("local_id", item.id); put("server_id", item.serverId ?: JSONObject.NULL)
                put("local", item.local); put("server_base", item.base ?: JSONObject.NULL)
                put("deleted", item.deleted); put("pending", item.dirty)
                put("has_conflict", item.conflict != null)
                put("conflict", item.conflict?.let { if (it == "null") JSONObject.NULL else JSONObject(it) }
                    ?: JSONObject.NULL)
            }) }
        })
        put("operations", org.json.JSONArray().apply {
            readableDatabase.rawQuery("SELECT payload FROM operations ORDER BY rowid", null).use { cursor ->
                while (cursor.moveToNext()) put(JSONObject(cursor.getString(0)))
            }
        })
    }.toString(2)
}
