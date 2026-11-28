package com.mindvoid.app

import android.app.Application
import android.content.Context
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.io.IOException
import java.time.Instant
import java.util.concurrent.TimeUnit

class MindVoidApp : Application() {
    val store by lazy { Store(this) }
    val credentials by lazy { Credentials(this) }
    val syncMutex = Mutex()

    override fun onCreate() {
        super.onCreate()
        val periodic = PeriodicWorkRequestBuilder<SyncWorker>(15, TimeUnit.MINUTES)
            .setConstraints(syncConstraints()).build()
        WorkManager.getInstance(this).enqueueUniquePeriodicWork(
            "mindvoid-periodic", ExistingPeriodicWorkPolicy.KEEP, periodic
        )
    }

    fun sync(followUp: Boolean = false) {
        WorkManager.getInstance(this).enqueueUniqueWork(
            "mindvoid-sync", if (followUp) ExistingWorkPolicy.APPEND_OR_REPLACE else ExistingWorkPolicy.KEEP,
            OneTimeWorkRequestBuilder<SyncWorker>().setConstraints(syncConstraints()).build()
        )
    }
}

private fun syncConstraints(): Constraints = Constraints.Builder()
    .setRequiredNetworkType(NetworkType.CONNECTED).build()

// Kept separate from scheduling so reconciliation can be exercised with a real local DB.
class SyncEngine(private val store: Store, private val api: Api) {
    fun run(): Boolean {
        store.status("Syncing...")
        // Replay receipts before importing remote rows: a lost create response may already
        // appear on the server but still have no server ID in our local item.
        val snapshot = api.request("/sync/snapshot")
        store.bindIdentity(snapshot)
        repeat(100) {
            store.pendingCompletedCleanup()?.let { pending ->
                try {
                    store.acknowledgeCompletedCleanup(pending,
                        api.request("/processing/completed/cleanup", pending.getJSONObject("payload")))
                } catch (error: HttpFailure) {
                    if ((error.status == 409 && error.response.optJSONObject("detail")?.optString("code") == "cleanup_changed")
                        || error.status == 404) {
                        store.rejectCompletedCleanup(pending)
                        store.acceptSnapshot(api.request("/sync/snapshot"))
                        store.saveProposals(api.request("/processing/proposals"))
                    }
                    throw error
                }
            }
            val operation = store.nextOperation()
            if (operation == null) {
                store.acceptSnapshot(api.request("/sync/snapshot"))
                val capabilities = snapshot.optJSONArray("capabilities")
                if (capabilities != null && (0 until capabilities.length()).any {
                    capabilities.optString(it) == "thought_proposals"
                }) {
                    store.saveProposals(api.request("/processing/proposals"))
                }
                if (capabilities != null && (0 until capabilities.length()).any {
                    capabilities.optString(it) == "action_proposals"
                }) store.saveProcessingStatus(api.request("/processing/status"))
                if (store.pendingCompletedCleanup() != null) {
                    store.status("Completed-thought removal queued; sync will continue.")
                    return false
                }
                val conflicts = store.list().count { it.conflict != null }
                store.status(if (conflicts > 0) "$conflicts conflict(s): choose which copy to keep."
                    else "Synced ${Instant.now()}")
                return true
            }

            if (operation.payload.optJSONObject("fields")?.has("x_pos") == true) {
                val capabilities = snapshot.optJSONArray("capabilities")
                check(capabilities != null && (0 until capabilities.length()).any {
                    capabilities.optString(it) == "thought_positions"
                }) { "Server update required for spatial sync. Your thought and its position remain saved locally." }
            }
            try {
                store.acknowledge(operation, api.request("/sync/operations", operation.payload))
            } catch (error: HttpFailure) {
                val detail = error.response.optJSONObject("detail")
                if (error.status == 409 && detail?.optString("code") == "conflict") {
                    check(operation.payload.has("thought_id") && detail.has("remote")) {
                        "Invalid conflict response; pending operation retained"
                    }
                    val remote = detail.optJSONObject("remote")
                    check(detail.isNull("remote") || remote != null) { "Invalid remote conflict copy" }
                    if (remote != null) {
                        check(remote.getLong("id") == operation.payload.getLong("thought_id") &&
                            remote.getString("revision").length == 64 && remote.has("created_at")) {
                            "Invalid conflict ID/revision"
                        }
                        captureFields(remote)
                    }
                    store.conflict(operation, remote)
                } else throw error
            }
        }
        store.status("More items are queued; sync will continue.")
        return false
    }
}

fun proposalMatchesLocal(proposal: org.json.JSONObject, item: InboxItem?): Boolean {
    if (item == null || item.dirty || item.deleted || item.conflict != null || item.base == null) return false
    val source = proposal.optJSONObject("source") ?: return false
    return item.serverId == proposal.optLong("thought_id") &&
        item.base.optString("created_at") == source.optString("created_at") &&
        item.local.optString("title") == source.optString("title") &&
        item.local.optString("content") == source.optString("content") &&
        item.local.optBoolean("needs_action") == source.optBoolean("needs_action")
}

class SyncWorker(context: Context, parameters: WorkerParameters) : CoroutineWorker(context, parameters) {
    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val app = applicationContext as MindVoidApp
        try {
            val connection = app.credentials.load()
            if (connection == null) {
                app.store.status("Saved offline. Configure your server to sync.")
                return@withContext Result.success()
            }
            app.syncMutex.withLock {
                if (SyncEngine(app.store, Api(connection)).run()) Result.success() else Result.retry()
            }
        } catch (error: CancellationException) {
            throw error
        } catch (error: HttpFailure) {
            app.store.status(if (error.status == 401) "Login expired or rejected. Open Server and sign in again."
                else error.message ?: "Server rejected sync")
            if (error.status >= 500 || error.status == 429) Result.retry() else Result.failure()
        } catch (error: IOException) {
            app.store.status("Offline / connection error: ${error.message}. Captures remain saved; retry scheduled.")
            Result.retry()
        } catch (error: Exception) {
            // Persist schema, identity and keystore failures visibly; never discard the outbox.
            app.store.status("Sync stopped: ${error.message ?: error.javaClass.simpleName}. Local data retained.")
            Result.failure()
        }
    }
}
