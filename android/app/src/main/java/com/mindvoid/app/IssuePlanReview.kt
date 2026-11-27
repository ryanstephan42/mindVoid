package com.mindvoid.app

import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONObject

@Composable
internal fun IssuePlanReview(app: MindVoidApp, onDismiss: () -> Unit) {
    var data by remember { mutableStateOf<JSONObject?>(null) }
    var repository by remember { mutableStateOf("") }
    var number by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    fun refresh(path: String? = null, payload: JSONObject? = null) {
        scope.launch {
            busy = true; error = null
            try {
                val response = withContext(Dispatchers.IO) {
                    app.syncMutex.withLock {
                        val connection = app.credentials.load() ?: throw java.io.IOException("Connect your server first.")
                        val api = Api(connection)
                        if (path != null) api.request(path, payload)
                        api.request("/processing/issues")
                    }
                }
                response.getJSONArray("watches")
                data = response
                if (repository.isEmpty()) repository = response.getJSONArray("repositories").optString(0)
            } catch (failure: Exception) {
                if (failure is CancellationException) throw failure
                error = failure.message ?: "Could not load issue plans"
            } finally { busy = false }
        }
    }
    LaunchedEffect(Unit) { refresh() }
    AlertDialog(onDismissRequest = { if (!busy) onDismiss() },
        title = { Text("Issue plans") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                Text("Only explicitly watched issues are eligible. Every plan needs its own approval. " +
                    "Plans use Copilot allowance, one at a time, without tools or repository writes.")
                error?.let { Text(it) }
                OutlinedTextField(repository, { repository = it }, label = { Text("Allowed owner/repository") })
                OutlinedTextField(number, { number = it }, label = { Text("Issue number") })
                TextButton(enabled = !busy && repository.isNotBlank() && (number.toIntOrNull() ?: 0) > 0,
                    onClick = {
                        refresh("/processing/issues/watch", JSONObject().put("repository", repository)
                            .put("number", number.toInt()))
                    }) { Text("Watch this issue only") }
                data?.optJSONArray("watches")?.let { watches ->
                    for (index in 0 until watches.length()) {
                        val watch = watches.getJSONObject(index)
                        Text("${watch.getString("repository")} #${watch.getInt("number")}")
                        watch.optJSONObject("issue")?.let { issue ->
                            Text(issue.getString("title"))
                            Text(issue.getString("body"))
                            TextButton(enabled = !busy && issue.getString("state") == "open",
                                onClick = {
                                    refresh("/processing/issues/${watch.getString("id")}/plan",
                                        JSONObject().put("issue_hash", watch.getString("issue_hash")))
                                }) { Text("Approve read-only agent plan") }
                        }
                        if (!watch.isNull("error")) Text(watch.getString("error"))
                        watch.optJSONArray("plans")?.let { plans ->
                            for (planIndex in 0 until plans.length()) {
                                val plan = plans.getJSONObject(planIndex)
                                Text("Run ${plan.getString("id")}: ${plan.getString("status")}")
                                if (plan.optString("issue_hash") != watch.optString("issue_hash")) {
                                    Text("This plan belongs to an earlier issue revision.")
                                }
                                if (!plan.isNull("plan")) Text(plan.getString("plan"))
                                if (!plan.isNull("error")) Text(plan.getString("error"))
                            }
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(enabled = !busy, onClick = onDismiss) { Text("Back to the Void") } },
        dismissButton = { TextButton(enabled = !busy, onClick = { refresh() }) { Text("Refresh") } })
}
