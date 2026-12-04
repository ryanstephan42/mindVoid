package com.mindvoid.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.systemBars
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.IconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.sync.withLock
import org.json.JSONObject

class MainActivity : ComponentActivity() {
    private var active by mutableStateOf(false)
    override fun onResume() { super.onResume(); active = true }
    override fun onPause() { active = false; super.onPause() }
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme(colorScheme = darkColorScheme()) { VoidHome(application as MindVoidApp, active) }
        }
        (application as MindVoidApp).sync()
    }
}

@Composable
private fun VoidHome(app: MindVoidApp, active: Boolean) {
    val version by app.store.changes.collectAsState()
    val items = remember(version) { app.store.list() }
    val visible = items.filter { !it.deleted }
    val savedProposals = remember(version) { app.store.metadata("proposals")?.let(::JSONObject) }
    val thoughtStates = visible.associate { it.id to thoughtActionState(it, savedProposals) }
    val actionMarks = thoughtStates.mapNotNull { (id, state) ->
        thoughtActionMark(state, thoughtActionRecord(state, savedProposals))?.let { id to it }
    }.toMap()
    val completedThoughts = visible.mapNotNull { item ->
        thoughtStates[item.id]?.takeIf { it.optBoolean("completed") }?.let { item to it }
    }
    val savedMap = remember(version) { readSavedMap(app.store.metadata("map")) }
    val density = LocalDensity.current.density
    val keyboardVisible = WindowInsets.ime.getBottom(LocalDensity.current) > 0
    val focus = LocalFocusManager.current
    var camera by remember { mutableStateOf(app.store.metadata("camera")?.let(VoidCamera::parse) ?: VoidCamera()) }
    var fitted by remember { mutableStateOf(app.store.metadata("camera") != null) }
    var size by remember { mutableStateOf(Size.Zero) }
    val nodeSizes = remember { mutableMapOf<String, Size>() }
    var draft by rememberSaveable { mutableStateOf("") }
    var focusedId by remember { mutableStateOf<String?>(null) }
    var menu by remember { mutableStateOf(false) }
    var search by remember { mutableStateOf(false) }
    var details by remember { mutableStateOf(false) }
    var editor by remember { mutableStateOf<InboxItem?>(null) }
    var clarificationQuestion by remember { mutableStateOf<String?>(null) }
    var settings by remember { mutableStateOf(false) }
    var proposals by remember { mutableStateOf(false) }
    var reviewThought by remember { mutableStateOf<InboxItem?>(null) }
    var forceThought by remember { mutableStateOf<InboxItem?>(null) }
    var forceBusy by remember { mutableStateOf(false) }
    var completedRemoval by remember { mutableStateOf<List<Pair<InboxItem, JSONObject>>?>(null) }
    var issuePlans by remember { mutableStateOf(false) }
    var actionPreferences by remember { mutableStateOf(false) }
    var deleting by remember { mutableStateOf<InboxItem?>(null) }
    var resolving by remember { mutableStateOf<InboxItem?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(active) {
        if (!active) return@LaunchedEffect
        var interval = 5000L
        while (true) {
            delay(interval)
            if (app.store.metadata("proposals") == null) continue
            try {
                withContext(Dispatchers.IO) {
                    app.syncMutex.withLock {
                        val connection = app.credentials.load() ?: throw java.io.IOException("Connect your server first")
                        app.store.saveProposals(Api(connection).request("/processing/proposals"))
                    }
                }
                interval = 5000L
            } catch (failure: Exception) {
                if (failure is CancellationException) throw failure
                app.store.proposalRefreshError(failure.message ?: "Suggested actions refresh failed")
                interval = 30000L
            }
        }
    }
    val export = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/json")) { uri ->
        if (uri != null) scope.launch {
            try {
                withContext(Dispatchers.IO) {
                    val output = app.contentResolver.openOutputStream(uri)
                        ?: throw java.io.IOException("Cannot open export destination")
                    output.bufferedWriter().use { it.write(app.store.export()) }
                }
            } catch (failure: Exception) {
                if (failure is CancellationException) throw failure
                error = "Export failed: ${failure.message}"
            }
        }
    }
    fun mutate(followUp: Boolean = false, action: () -> Unit) {
        try { action(); app.sync(followUp) }
        catch (failure: Exception) { error = "Could not save: ${failure.message}" }
    }
    fun saveView(view: VoidCamera) {
        try { app.store.saveCamera(view); fitted = true }
        catch (failure: Exception) { error = "Could not save your view: ${failure.message}" }
    }
    fun drop() {
        if (draft.isBlank() || draft.length > 10000) return
        mutate {
            focusedId = app.store.save(null, "", draft, false, position = newThoughtPosition(camera, visible.size))
            draft = ""; focus.clearFocus(); saveView(camera)
        }
    }
    fun forceAction(expected: InboxItem) {
        scope.launch {
            forceBusy = true
            try {
                val reconsidered = withContext(Dispatchers.IO) {
                    app.syncMutex.withLock {
                        val connection = app.credentials.load() ?: throw java.io.IOException("Connect your server first")
                        val api = Api(connection)
                        check(SyncEngine(app.store, api).run()) { "Finish syncing before forcing this thought." }
                        val current = app.store.list().find { it.id == expected.id }
                            ?: error("This thought was removed; nothing was forced")
                        check(current.generation == expected.generation &&
                            captureFields(current.local).toString() == captureFields(expected.local).toString() &&
                            (expected.base == null || current.base?.optString("created_at") == expected.base.optString("created_at"))) {
                            "This thought changed; nothing was forced. Long-press its current copy."
                        }
                        val saved = app.store.metadata("proposals")?.let(::JSONObject)
                        val state = thoughtActionState(current, saved)
                            ?: error("Sync the current thought before forcing it")
                        api.request("/processing/thoughts/${current.serverId}/force",
                            JSONObject().put("source_revision", state.getString("source_revision")))
                        app.store.saveProposals(api.request("/processing/proposals"))
                        current
                    }
                }
                forceThought = null
                reviewThought = reconsidered
                proposals = true
            } catch (failure: Exception) {
                if (failure is CancellationException) throw failure
                error = failure.message ?: "Could not force interpretation"
            } finally { forceBusy = false }
        }
    }
    LaunchedEffect(visible.isNotEmpty(), size, keyboardVisible) {
        if (!fitted && !keyboardVisible && visible.isNotEmpty() && size.width > 0 && size.height > 0) {
            withFrameNanos { }
            camera = fitVoid(visible, nodeSizes, size, density)
            saveView(camera)
        }
    }
    Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.systemBars).imePadding()) {
        VoidSurface(visible, savedMap, camera, size, nodeSizes, focusedId,
            modifier = Modifier.fillMaxSize().onSizeChanged { size = Size(it.width.toFloat(), it.height.toFloat()) },
            onCamera = { camera = it; fitted = true },
            onCameraSaved = ::saveView,
            onEdit = { editor = it; focusedId = it.id; focus.clearFocus() },
            onMove = { item, point -> mutate { app.store.move(item, point); focusedId = item.id } },
            onSpaceTap = { focus.clearFocus(); focusedId = null },
            actionMarks = actionMarks,
            onAction = { item ->
                focus.clearFocus(); focusedId = item.id
                val state = thoughtStates[item.id]
                if (state?.optBoolean("completed") == true) completedRemoval = listOf(item to state)
                else { reviewThought = item; proposals = true }
            },
            onForce = { item -> forceThought = item; focusedId = item.id; focus.clearFocus() })
        Row(Modifier.align(Alignment.TopCenter).fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically) {
            IconButton(enabled = completedThoughts.isNotEmpty() && app.store.pendingCompletedCleanup() == null,
                onClick = { completedRemoval = completedThoughts },
                modifier = Modifier.semantics { contentDescription = "Remove all completed thoughts (${completedThoughts.size})" }) {
                ThoughtActionGlyph(ThoughtActionMark.Completed, Modifier.size(22.dp),
                    Color(0xFFCBD5E1).copy(alpha = if (completedThoughts.isEmpty()) .3f else 1f))
            }
            Text("mindVoid", color = Color(0xFFCBD5E1), fontSize = 19.sp, modifier = Modifier.weight(1f))
            QuietControl("Find a thought", "search") { search = true }
            Box {
                QuietControl("More", "more") { menu = true }
                DropdownMenu(menu, { menu = false }) {
                    DropdownMenuItem(text = { Text("Sync now") }, onClick = { menu = false; app.sync() })
                    DropdownMenuItem(text = { Text("Add voice widget") },
                        onClick = { menu = false; VoiceWidget.requestPin(app) })
                    DropdownMenuItem(text = { Text("Connection") }, onClick = { menu = false; settings = true })
                    DropdownMenuItem(text = { Text("Sync details") }, onClick = { menu = false; details = true })
                    DropdownMenuItem(text = { Text("Issue plans") },
                        onClick = { menu = false; issuePlans = true })
                    DropdownMenuItem(text = { Text("Action preferences") },
                        onClick = { menu = false; actionPreferences = true })
                    DropdownMenuItem(text = { Text("Export my thoughts") },
                        onClick = { menu = false; export.launch("mindvoid-void.json") })
                }
            }
        }
        if (visible.isEmpty()) {
            Column(Modifier.align(Alignment.Center).padding(36.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                Text("A little space for your mind.", color = Color(0xFFCBD5E1), fontSize = 19.sp)
                Text("Drop a thought below. No sorting needed.", color = Color(0xFF94A3B8),
                    modifier = Modifier.padding(top = 10.dp))
            }
        }
        Column(Modifier.align(Alignment.BottomCenter).fillMaxWidth().padding(16.dp)) {
            val status = app.store.metadata("status").orEmpty()
            val processingStatus = app.store.metadata("processing_status")?.let(::JSONObject)
            val processing = processingStatus?.optJSONObject("worker")
            val workerAttention = processing != null &&
                (!processing.optBoolean("recent") || processing.optString("status") != "running")
            val notices = processingStatus?.optJSONObject("notices")
            val noticeAttention = notices != null && (!notices.optBoolean("recent") || notices.optString("status") != "running")
            val backup = processingStatus?.optJSONObject("backup")
            val backupAttention = backup != null && (!backup.optBoolean("recent") || backup.optString("status") != "ready")
            val suggestionError = app.store.metadata("proposal_refresh_error").orEmpty()
            val records = savedProposals?.optJSONArray("proposals")
            val orphanAttention = records != null && (0 until records.length()).any {
                val record = records.getJSONObject(it)
                record.isNull("source") && (record.optString("status") == "uncertain" ||
                    record.optString("notice_status") in setOf("uncertain", "failed"))
            }
            val processingAttention = workerAttention || backupAttention || noticeAttention ||
                suggestionError.isNotBlank() || orphanAttention
            val attention = items.any { it.conflict != null } || listOf("error", "stopped", "expired", "rejected", "HTTP", "required")
                .any { status.contains(it, ignoreCase = true) }
            if (attention || savedMap.warning != null || processingAttention) {
                TextButton(onClick = {
                    if (processingAttention && !attention && savedMap.warning == null) {
                        reviewThought = null; proposals = true
                    } else details = true
                }, modifier = Modifier.align(Alignment.CenterHorizontally)) {
                    Text(if (suggestionError.isNotBlank() && !attention) "Suggestions need attention"
                        else if (savedMap.warning != null) "Some drawings need attention"
                        else if (noticeAttention && !workerAttention && !attention) "Reminders need attention"
                        else if (backupAttention && !workerAttention && !attention) "Backups need attention"
                        else if (orphanAttention && !attention) "An earlier action needs verification"
                        else if (processingAttention && !attention) "Processing needs attention" else "Sync needs attention",
                        color = Color(0xFFFBBF24))
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                QuietControl("Bring the void into view", "home") {
                    camera = fitVoid(visible, nodeSizes, size, density); saveView(camera); focus.clearFocus()
                }
                Surface(shape = RoundedCornerShape(28.dp), color = Color(0xEE1E293B),
                    modifier = Modifier.weight(1f).border(1.dp, Color(0xFF334155), RoundedCornerShape(28.dp))) {
                    Row(Modifier.padding(start = 18.dp, end = 6.dp, top = 4.dp, bottom = 4.dp),
                        verticalAlignment = Alignment.CenterVertically) {
                        BasicTextField(draft, { draft = it }, textStyle = TextStyle(color = Color.White, fontSize = 16.sp),
                            cursorBrush = SolidColor(Color(0xFF60A5FA)), maxLines = 4,
                            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                            keyboardActions = KeyboardActions(onSend = { drop() }),
                            modifier = Modifier.weight(1f).padding(vertical = 8.dp)
                                .semantics { contentDescription = "What's on your mind?" },
                            decorationBox = { input ->
                                Box {
                                    if (draft.isEmpty()) Text("What's on your mind?", color = Color(0xFF94A3B8))
                                    input()
                                }
                            })
                        IconButton(onClick = {
                            try {
                                app.store.saveCamera(camera); fitted = true
                                focus.clearFocus()
                                app.startActivity(VoiceCaptureActivity.captureIntent(app))
                            } catch (failure: android.content.ActivityNotFoundException) {
                                error = "Voice capture is unavailable; your draft is unchanged."
                            } catch (failure: android.database.sqlite.SQLiteException) {
                                error = "Could not preserve your view: ${failure.message}"
                            }
                        }) {
                            Icon(painterResource(R.drawable.ic_voice), contentDescription = "Dictate a thought",
                                tint = Color(0xFFCBD5E1), modifier = Modifier.size(22.dp))
                        }
                        TextButton(onClick = ::drop, enabled = draft.isNotBlank() && draft.length <= 10000) {
                            Text("Drop")
                        }
                    }
                }
            }
            if (draft.length > 10000) Text("This thought is over 10,000 characters. Shorten it before dropping.",
                color = Color(0xFFFCA5A5), modifier = Modifier.padding(top = 8.dp))
        }
    }
    if (search) {
        SearchThoughts(visible, onDismiss = { search = false }) { item ->
            val dimensions = nodeSizes[item.id] ?: Size(180f, 50f)
            camera = VoidCamera(ThoughtPosition(item.position.x + dimensions.width / 2,
                item.position.y + dimensions.height / 2), 1f)
            focusedId = item.id; search = false; saveView(camera)
        }
    }
    if (actionPreferences) ActionPreferences(app) { actionPreferences = false }
    if (details) {
        AlertDialog(onDismissRequest = { details = false }, title = { Text("Your thoughts stay here") },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    Text(app.store.metadata("status") ?: "Saved on this phone. Connect a server when you're ready.")
                    savedMap.warning?.let { Text(it, Modifier.padding(top = 8.dp)) }
                    items.filter { it.conflict != null || it.deleted }.forEach { item ->
                        Text(item.local.getString("content"), maxLines = 3, modifier = Modifier.padding(top = 16.dp))
                        if (item.conflict != null) TextButton(onClick = { details = false; resolving = item }) { Text("Choose a copy") }
                        else Text("Removal queued", style = MaterialTheme.typography.bodySmall)
                    }
                }
            },
            confirmButton = { TextButton(onClick = { details = false }) { Text("Back to the void") } })
    }
    if (editor != null) {
        val current = editor
        val question = clarificationQuestion
        Editor(current, clarification = question,
            onDismiss = { editor = null; clarificationQuestion = null },
            onRemove = { deleting = current; editor = null; clarificationQuestion = null }) { title, content, action ->
            mutate {
                val id = app.store.save(current?.id, title, content, action, expected = current)
                editor = null
                clarificationQuestion = null
                if (question != null) {
                    reviewThought = app.store.list().first { it.id == id }
                    proposals = true
                }
            }
        }
    }
    if (settings) ServerSettings(app, onDismiss = { settings = false })
    if (proposals) ProposalReview(app, reviewThought,
        onEdit = { item, question -> proposals = false; editor = item; clarificationQuestion = question },
        onDismiss = { proposals = false; reviewThought = null })
    if (issuePlans) IssuePlanReview(app, onDismiss = { issuePlans = false })
    forceThought?.let { current ->
        AlertDialog(onDismissRequest = { if (!forceBusy) forceThought = null },
            title = { Text("Force action") },
            text = {
                Column {
                    Text(current.local.getString("content"), maxLines = 4)
                    Text("Try interpreting this thought as an action. Nothing is approved or executed. " +
                        "Missing times, expense details or unclear intent will ask for more details. " +
                        "Dates use this thought's saved server timestamp in America/New_York. " +
                        "Forced thoughts stay manual even when automatic approval is enabled.",
                        Modifier.padding(top = 12.dp))
                    thoughtActionRecord(thoughtStates[current.id], savedProposals)?.optJSONObject("proposal")
                        ?.optString("reason")?.let { Text(it, Modifier.padding(top = 12.dp)) }
                }
            },
            confirmButton = { TextButton(enabled = !forceBusy, onClick = { forceAction(current) }) {
                Text(if (forceBusy) "Queuing..." else "Interpret as action")
            } },
            dismissButton = { TextButton(enabled = !forceBusy, onClick = { forceThought = null }) { Text("Cancel") } })
    }
    completedRemoval?.let { selection ->
        AlertDialog(onDismissRequest = { completedRemoval = null },
            title = { Text(if (selection.size == 1) "Remove completed thought?" else "Remove ${selection.size} completed thoughts?") },
            text = {
                Column {
                    if (selection.size == 1) Text(selection.single().first.local.getString("content"), maxLines = 4)
                    if (selection.size == 1) TextButton(onClick = {
                        reviewThought = selection.single().first
                        completedRemoval = null
                        proposals = true
                    }) { Text("View action receipts") }
                    Text("Only these completed thoughts and their links will be removed. External tasks, events, " +
                        "expenses and delivered reminders are unchanged. Removal is queued offline; the server " +
                        "checks the entire selection before removing anything.", Modifier.padding(top = 12.dp))
                }
            },
            confirmButton = { TextButton(onClick = {
                mutate(followUp = true) { app.store.queueCompletedRemoval(selection); completedRemoval = null }
            }) { Text(if (selection.size == 1) "Remove thought" else "Remove ${selection.size} thoughts") } },
            dismissButton = { TextButton(onClick = { completedRemoval = null }) { Text("Cancel") } })
    }
    deleting?.let { current ->
        AlertDialog(onDismissRequest = { deleting = null }, title = { Text("Delete thought?") },
            text = { Text("The deletion is saved offline and synced later. Its server links will also be removed. Drawings are unchanged.") },
            confirmButton = { TextButton(onClick = { mutate { app.store.delete(current.id); deleting = null } }) { Text("Delete") } },
            dismissButton = { TextButton(onClick = { deleting = null }) { Text("Cancel") } })
    }

    resolving?.let { current ->
        val remote = if (current.conflict == "null") null else JSONObject(current.conflict!!)
        AlertDialog(onDismissRequest = { resolving = null }, title = { Text("Choose which copy to keep") },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    Text("Phone${if (current.deleted) " (delete requested)" else ""}:\n${current.local}")
                    Text("\nServer:\n${remote ?: "Deleted on server"}")
                    Text("\nKeep phone retries against this server version (or recreates a deleted/replaced thought). " +
                        "If the server locked its position, keeping your text restores that locked position. " +
                        "Use server discards your local edit or move.")
                }
            },
            confirmButton = { TextButton(onClick = { mutate { app.store.resolve(current.id, true); resolving = null } }) { Text("Keep phone") } },
            dismissButton = { TextButton(onClick = { mutate { app.store.resolve(current.id, false); resolving = null } }) { Text("Use server") } })
    }
    error?.let { message ->
        AlertDialog(onDismissRequest = { error = null }, title = { Text("Could not complete action") },
            text = { Text(message) }, confirmButton = { TextButton(onClick = { error = null }) { Text("OK") } })
    }
}

@Composable
private fun ProposalReview(app: MindVoidApp, thought: InboxItem?, onEdit: (InboxItem, String) -> Unit, onDismiss: () -> Unit) {
    val version by app.store.changes.collectAsState()
    val saved = remember(version) { app.store.metadata("proposals")?.let(::JSONObject) }
    val array = saved?.optJSONArray("proposals")
    val current = app.store.list().find { it.id == thought?.id }
    val records = (if (array == null) emptyList() else (0 until array.length()).map { array.getJSONObject(it) }).filter {
        if (thought != null) current?.base?.optString("created_at") == thought.base?.optString("created_at") &&
            receiptBelongsToThought(it, current)
        else it.optString("status") in setOf("failed", "uncertain") ||
            it.optString("notice_status") in setOf("failed", "uncertain")
    }
    val proposed = records.singleOrNull { it.optString("status") == "proposed" && !it.isNull("source") }
        ?.takeIf { it.optJSONObject("action") != null && proposalMatchesLocal(it, current) }
    val clarification = records.singleOrNull { it.optString("status") == "needs_details" }
    val question = clarification?.optJSONObject("proposal")?.getString("reason")
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var recoveryId by remember { mutableStateOf<String?>(null) }
    var recoveryReference by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    fun refresh(decision: JSONObject? = null, operation: String = "dismiss", reference: String? = null,
                duplicateDecision: String? = null) {
        scope.launch {
            busy = true
            error = null
            try {
                withContext(Dispatchers.IO) {
                    app.syncMutex.withLock {
                        val connection = app.credentials.load()
                            ?: throw java.io.IOException("Connect your server first. Thoughts remain saved offline.")
                        val api = Api(connection)
                        check(SyncEngine(app.store, api).run()) { "Finish syncing your pending thoughts before deciding." }
                        if (decision != null) {
                            if (operation in setOf("approve", "dismiss")) {
                                val item = app.store.list().find { it.serverId == decision.getLong("thought_id") }
                                check(proposalMatchesLocal(decision, item)) {
                                    "Your thought has changed or is not synced. Refresh before deciding."
                                }
                            }
                            val payload = JSONObject().put("source_revision", decision.getString("source_revision"))
                                .put("proposal_hash", decision.opt("proposal_hash") ?: JSONObject.NULL)
                            if (operation == "approve") {
                                decision.optJSONObject("action")?.let {
                                    payload.put("kind", it.getString("kind"))
                                    if (it.getString("kind") == "family_task") {
                                        it.optJSONObject("details")?.let { detail ->
                                            payload.put("list_type", detail.getString("list_type"))
                                        }
                                    }
                                }
                            }
                            reference?.let { payload.put("reference", it) }
                            duplicateDecision?.let {
                                payload.put("duplicate_decision", it)
                                    .put("duplicate_hash", decision.getJSONObject("duplicate").getString("hash"))
                            }
                            api.request("/processing/proposals/${decision.getString("id")}/$operation", payload)
                        }
                        app.store.saveProposals(api.request("/processing/proposals"))
                    }
                }
            } catch (failure: Exception) {
                if (failure is CancellationException) throw failure
                error = failure.message ?: "Could not load suggested actions"
            } finally { busy = false }
        }
    }
    LaunchedEffect(Unit) { refresh() }
    AlertDialog(onDismissRequest = { if (!busy) onDismiss() },
        title = { Text(if (thought == null) "Action recovery" else "Action for this thought") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                question?.let {
                    Text("Action needs details", style = MaterialTheme.typography.titleMedium)
                    Text(it, color = Color(0xFFFBBF24))
                    Text("Update the complete thought with your answer. It will be reconsidered for manual approval; nothing is created now.")
                }
                Text(if (thought == null) "Failures and uncertain deliveries need verification; no blind retry creates another action."
                    else if (question != null) "Missing details affect only their action; other actions keep their own outcomes."
                    else "Approve or deny this action, or return to the Void and decide later.")
                app.store.metadata("proposal_refresh_error")?.takeIf { it.isNotBlank() }?.let {
                    Text(it, color = Color(0xFFFCA5A5))
                }
                app.store.metadata("processing_status")?.let(::JSONObject)?.optJSONObject("worker")?.let { worker ->
                    if (!worker.optBoolean("recent") || worker.optString("status") != "running") {
                        Text("Processing worker needs server attention.", color = Color(0xFFFCA5A5))
                        if (!worker.isNull("error")) Text(worker.getString("error"))
                    }
                    app.store.metadata("processing_status")?.let(::JSONObject)?.optJSONObject("backup")?.let { backup ->
                        if (!backup.optBoolean("recent") || backup.optString("status") != "ready") {
                            Text("Daily backup needs server attention.", color = Color(0xFFFCA5A5))
                        }
                        app.store.metadata("processing_status")?.let(::JSONObject)?.optJSONObject("notices")?.let { notices ->
                            if (!notices.optBoolean("recent") || notices.optString("status") != "running") {
                                Text("Scheduled reminders need server attention.", color = Color(0xFFFCA5A5))
                            }
                        }
                    }
                }
                error?.let { Text(it, color = Color(0xFFFCA5A5), modifier = Modifier.padding(top = 12.dp)) }
                if (records.isEmpty()) Text(if (busy) "Checking..." else if (thought == null) "No action failures to review."
                    else if (current?.dirty == true) "Updated thought saved locally; waiting for sync and consideration."
                    else "No current action to review. Long-press this thought to force interpretation.",
                    modifier = Modifier.padding(top = 12.dp))
                records.forEach { record ->
                    val task = record.optJSONObject("task")
                    val action = record.optJSONObject("action")
                    val kind = action?.optString("kind") ?: "family_task"
                    val status = record.getString("status")
                    Text(task?.optString("title") ?: action?.optString("title")
                        ?: if (status == "needs_details") "Clarification required" else "Considering a thought",
                        style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(top = 20.dp))
                    task?.let {
                        Text(it.getString("description"))
                        Text("${action?.optJSONObject("destination")?.optString("label") ?: "Family task"} - ${it.getString("priority").lowercase()} priority")
                        Text(if (it.isNull("dueDate")) "No due date" else "Due: ${it.getString("dueDate")}")
                        val assignee = action?.optJSONObject("destination")?.optJSONObject("assignee")
                        Text(if (assignee == null) "Unassigned" else "Assigned to: ${assignee.getString("name")}")
                        Text("No repeating schedule. A due date is not a notification promise.")
                    }
                    if (task == null && action != null) ActionSummary(action)
                    if (status == "proposed" && current != null &&
                        action?.optJSONObject("details")?.optJSONObject("inferences") != null) {
                        TextButton(enabled = !busy, onClick = {
                            onEdit(current, "Replace any inferred time or duration with explicit values in the complete thought.")
                        }) { Text("Correct inferred details") }
                    }
                    record.optJSONObject("source")?.let {
                        Text("From: ${it.getString("content")}", maxLines = 4, modifier = Modifier.padding(top = 8.dp))
                    }
                    if (record.isNull("source")) Text("Historical receipt from an earlier version; not a current suggestion.")
                    record.optJSONObject("proposal")?.optString("reason")?.let { reason ->
                        if (status != "needs_details" || question == null) Text(reason)
                        if (status == "needs_details" && (question == null || proposed != null) &&
                            current != null && proposalMatchesLocal(record, current)) {
                            TextButton(enabled = !busy, onClick = { onEdit(current, reason) }) {
                                Text("Add details for this action")
                            }
                        }
                    }
                    action?.optJSONObject("destination")?.optString("label")?.let { Text("Destination: $it") }
                    if (!record.isNull("external_id")) Text("Destination reference: ${record.getString("external_id")}")
                    if (!record.isNull("notice_external_id") && record.has("notice_external_id"))
                        Text("Delivered notice reference: ${record.getString("notice_external_id")}")
                    record.optString("receipt_link").takeIf { it.startsWith("https://github.com/") }?.let { link ->
                        val uri = androidx.compose.ui.platform.LocalUriHandler.current
                        TextButton(onClick = { uri.openUri(link) }) { Text("Open created issue") }
                    }
                    if (record.optString("approval_mode") == "automatic") Text("Approved by your opt-in automatic policy")
                    Text(when (status) {
                        "queued" -> "Queued for consideration"
                        "classifying" -> "Considering this thought"
                        "none" -> "No action suggested; long-press the thought to force interpretation"
                        "needs_details" -> "Add the missing details to this thought; no action is approved"
                        "dismissed" -> "Denied; no action will be created"
                        "proposed" -> "Awaiting your approval"
                        "held" -> "Held for duplicate review; other actions can proceed"
                        "kept" -> "Kept existing candidate; no new action created"
                        "stale" -> "Superseded; this version will not create a new action"
                        "approved", "preparing", "sending" -> "Approved; delivery pending"
                        "done" -> when (kind) {
                            "grocery_item" -> "Added to the shared Grocery List"
                            "calendar_event" -> "Created in the approved family calendars"
                            "budget_entry" -> "Expense recorded"
                            "github_issue" -> "GitHub issue created. Agent kickoff is a separate approval in Issue plans."
                            "reminder" -> "Reminder: ${record.optString("notice_status", "scheduled")}"
                            else -> "Created in the family task board; household work is not marked complete"
                        }
                        "uncertain" -> "Delivery uncertain. Verify the destination; no blind retry will occur."
                        "failed" -> "Processing needs server attention"
                        else -> "Considering this thought"
                    })
                    if (!record.isNull("error")) Text(record.getString("error"), color = Color(0xFFFCA5A5))
                    if (!record.isNull("notice_error")) Text(record.getString("notice_error"), color = Color(0xFFFCA5A5))
                    record.optJSONObject("duplicate")?.getJSONObject("evidence")?.let { evidence ->
                        val coverage = evidence.getJSONArray("coverage")
                        for (index in 0 until coverage.length()) Text("Checked: ${coverage.getString(index)}")
                        if (!evidence.isNull("error")) Text(evidence.getString("error"), color = Color(0xFFFCA5A5))
                        val candidates = evidence.getJSONArray("candidates")
                        for (index in 0 until candidates.length()) {
                            val candidate = candidates.getJSONObject(index)
                            Text("Possible duplicate: ${candidate.optString("title")} - ${candidate.optString("state")}")
                            if (!candidate.isNull("provider_id")) Text("Existing reference: ${candidate.getString("provider_id")}")
                        }
                        if (status == "held" && proposalMatchesLocal(record, current)) {
                            if (evidence.isNull("error")) TextButton(enabled = !busy, onClick = {
                                refresh(record, "approve", duplicateDecision = "create_anyway")
                            }) { Text("Create anyway") }
                            if (candidates.length() > 0) TextButton(enabled = !busy, onClick = {
                                refresh(record, "dismiss", duplicateDecision = "keep_existing")
                            }) { Text("Keep existing; do not create") }
                            TextButton(enabled = !busy, onClick = {
                                refresh(record, "dismiss", duplicateDecision = "deny")
                            }) { Text("Deny held action") }
                            TextButton(enabled = !busy, onClick = {
                                refresh(record, "duplicate-refresh")
                            }) { Text("Refresh duplicate check") }
                        }
                    }
                    if (status == "proposed" && record !== proposed && proposalMatchesLocal(record, current)) {
                        Row {
                            TextButton(enabled = !busy, onClick = { refresh(record, "approve") }) { Text("Approve this action") }
                            TextButton(enabled = !busy, onClick = { refresh(record) }) { Text("Deny this action") }
                        }
                    }
                    if (status == "failed") TextButton(enabled = !busy,
                        onClick = { refresh(record, "retry") }) { Text("Retry processing") }
                    if (record.optString("notice_status") == "failed") TextButton(enabled = !busy,
                        onClick = { refresh(record, "retry-notice") }) { Text("Retry scheduled reminder") }
                    if (status == "uncertain" || record.optString("notice_status") == "uncertain") {
                        Text("Recovery verifies an existing record; it does not create another.")
                        if (kind == "calendar_event") {
                            TextButton(enabled = !busy, onClick = {
                                refresh(record, "verify-delivered", record.getString("id"))
                            }) { Text("Verify calendar event") }
                        } else {
                            TextButton(enabled = !busy, onClick = {
                                recoveryId = record.getString("id"); recoveryReference = ""
                            }) { Text("Verify delivered record") }
                            if (recoveryId == record.getString("id")) {
                                OutlinedTextField(recoveryReference, { recoveryReference = it },
                                    label = { Text(if (kind == "github_issue") "owner/repo#number" else "Destination record ID") })
                                TextButton(enabled = !busy && recoveryReference.isNotBlank(), onClick = {
                                    refresh(record, "verify-delivered", recoveryReference)
                                }) { Text("Verify only") }
                            }
                        }
                    }
                }
            }
        },
        confirmButton = {
            if (proposed != null) Row {
                TextButton(enabled = !busy, onClick = { refresh(proposed, "approve") }) { Text("Approve action") }
                TextButton(enabled = !busy, onClick = { refresh(proposed) }) { Text("Deny") }
            } else if (question != null && current != null) {
                TextButton(enabled = !busy, onClick = { onEdit(current, question) }) { Text("Add missing details") }
            } else TextButton(enabled = !busy, onClick = onDismiss) { Text("Back to the Void") }
        },
        dismissButton = {
            TextButton(enabled = !busy, onClick = { if (proposed != null || question != null) onDismiss() else refresh() }) {
                Text(if (proposed != null || question != null) "Back to the Void" else "Refresh")
            }
        })
}

@Composable
private fun ActionPreferences(app: MindVoidApp, onDismiss: () -> Unit) {
    var policy by remember { mutableStateOf(app.store.metadata("auto_approval")?.let(::JSONObject)) }
    var busy by remember { mutableStateOf(false) }
    var confirmEnable by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var selectedKinds by remember { mutableStateOf<Set<String>>(emptySet()) }
    val kindLabels = mapOf("family_task" to "Tasks and named task lists", "grocery_item" to "Grocery items",
        "calendar_event" to "Calendar events", "budget_entry" to "USD expenses",
        "github_issue" to "GitHub issues", "reminder" to "Scheduled reminders")
    val scope = rememberCoroutineScope()
    fun refresh(enabled: Boolean? = null) {
        scope.launch {
            busy = true
            error = null
            try {
                val result = withContext(Dispatchers.IO) {
                    app.syncMutex.withLock {
                        val connection = app.credentials.load() ?: throw java.io.IOException("Connect your server first")
                        val api = Api(connection)
                        if (enabled == true) {
                            check(SyncEngine(app.store, api).run()) { "Finish syncing existing captures before enabling." }
                        }
                        if (enabled == null) api.request("/processing/auto-approval") else {
                            val reviewed = policy ?: throw java.io.IOException("Refresh the policy first")
                            api.request("/processing/auto-approval", JSONObject()
                                .put("enabled", enabled).put("revision", reviewed.getLong("revision"))
                                .put("selected_kinds", org.json.JSONArray(selectedKinds.sorted()))
                                .put("configuration_hash", reviewed.opt("configuration_hash") ?: JSONObject.NULL))
                        }
                    }
                }
                app.store.saveAutoApproval(result)
                policy = result
                val selection = result.optJSONArray("selected_kinds") ?: result.optJSONArray("configured_kinds")
                selectedKinds = if (selection == null) emptySet()
                    else (0 until selection.length()).map { selection.getString(it) }.toSet()
            } catch (failure: Exception) {
                if (failure is CancellationException) throw failure
                error = failure.message ?: "Automatic approval policy could not be changed"
            } finally { busy = false; confirmEnable = false }
        }
    }
    LaunchedEffect(Unit) { refresh() }
    AlertDialog(onDismissRequest = { if (!busy) onDismiss() },
        title = { Text(if (confirmEnable) "Enable automatic actions?" else "Action preferences") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                Text("A small indicator on a thought opens its recommended action. Tap to approve or deny. " +
                    "Long-press a thought to force interpretation; this is never approval.")
                Row {
                    Checkbox(checked = policy?.optBoolean("enabled") == true,
                        enabled = !busy && policy != null,
                        onCheckedChange = { if (it) confirmEnable = true else refresh(false) })
                    Text("Automatically approve future actions", Modifier.padding(top = 13.dp))
                }
                Text("Choose kinds for future automatic approval. Unselected kinds stay manual; " +
                    "possible duplicates always require a separate manual decision.")
                policy?.optJSONArray("configured_kinds")?.let { kinds ->
                    for (index in 0 until kinds.length()) {
                        val kind = kinds.getString(index)
                        Row {
                            Checkbox(checked = kind in selectedKinds, enabled = !busy && !confirmEnable,
                                modifier = Modifier.semantics { contentDescription = "Automatically approve ${kindLabels[kind] ?: kind}" },
                                onCheckedChange = { checked ->
                                    selectedKinds = if (checked) selectedKinds + kind else selectedKinds - kind
                                })
                            Text(kindLabels[kind] ?: kind, Modifier.padding(top = 13.dp))
                        }
                    }
                }
                Text("Only new captures made after enablement on updated clients are eligible. " +
                    "Existing pending thoughts, edits, reconsiderations and older clients remain manual. " +
                    "Agent kickoff is always a separate manual approval.")
                Text("Turning it off stops new automatic approvals. Already approved or scheduled actions may still deliver.")
                policy?.optJSONArray("destinations")?.let { array ->
                    for (index in 0 until array.length()) Text(array.getString(index), Modifier.padding(top = 8.dp))
                }
                policy?.let { if (!it.isNull("warning")) Text(it.getString("warning"), color = Color(0xFFFBBF24)) }
                error?.let { Text(it, color = Color(0xFFFCA5A5)) }
            }
        },
        confirmButton = {
            TextButton(enabled = !busy && selectedKinds.isNotEmpty(),
                onClick = { if (confirmEnable) refresh(true) else confirmEnable = true }) {
                Text(if (confirmEnable) "Apply to future captures" else "Review selected kinds")
            }
        },
        dismissButton = {
            TextButton(enabled = !busy, onClick = { if (confirmEnable) confirmEnable = false else refresh() }) {
                Text(if (confirmEnable) "Cancel changes" else "Refresh")
            }
            if (!confirmEnable) TextButton(enabled = !busy, onClick = onDismiss) { Text("Back to the Void") }
        })
}

@Composable
private fun Editor(item: InboxItem?, onDismiss: () -> Unit, onRemove: () -> Unit,
                   clarification: String? = null,
                   onSave: (String, String, Boolean) -> Unit) {
    var title by remember(item?.id) {
        mutableStateOf(if (item == null || item.local.isNull("title")) "" else item.local.optString("title"))
    }
    var content by remember(item?.id) { mutableStateOf(item?.local?.getString("content").orEmpty()) }
    var action by remember(item?.id) { mutableStateOf(item?.local?.optBoolean("needs_action") ?: false) }
    var more by remember { mutableStateOf(false) }
    val changed = item == null || content != item.local.getString("content") ||
        title != item.local.optString("title").takeUnless { item.local.isNull("title") }.orEmpty() ||
        action != item.local.optBoolean("needs_action")
    val valid = content.isNotBlank() && content.length <= 10000 && title.length <= 200 &&
        (clarification == null || changed)
    AlertDialog(onDismissRequest = onDismiss, title = { Text(if (clarification == null) "Thought" else "Complete action details") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                clarification?.let {
                    Text(it, color = Color(0xFFFBBF24))
                    Text("Add your answer to the complete thought below. Saving requests review, not approval.")
                }
                OutlinedTextField(content, { content = it },
                    modifier = Modifier.fillMaxWidth().heightIn(min = 140.dp, max = 280.dp),
                    isError = content.length > 10000)
                if (content.length > 9500) Text("${content.length}/10000", style = MaterialTheme.typography.labelSmall)
                TextButton(onClick = { more = !more }) { Text(if (more) "Less" else "More") }
                if (more) {
                    OutlinedTextField(title, { title = it }, label = { Text("Title (optional)") }, singleLine = true,
                        isError = title.length > 200)
                    Row {
                        Checkbox(action, { action = it })
                        Text("Needs action", Modifier.padding(top = 13.dp))
                    }
                    if (item?.base?.optBoolean("is_locked") == true) Text("Its position is locked.")
                    TextButton(onClick = onRemove) { Text("Remove thought") }
                }
            }
        },
        confirmButton = { Button(onClick = { onSave(title, content, action) }, enabled = valid) {
            Text(if (clarification == null) "Keep" else "Save and review")
        } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } })
}

@Composable
private fun QuietControl(label: String, icon: String, onClick: () -> Unit) {
    IconButton(onClick = onClick, modifier = Modifier.semantics { contentDescription = label }) {
        Canvas(Modifier.size(22.dp)) {
            val color = Color(0xFF94A3B8)
            val unit = size.width / 22
            when (icon) {
                "search" -> {
                    drawCircle(color, 6 * unit, Offset(9 * unit, 9 * unit), style = Stroke(1.6f * unit))
                    drawLine(color, Offset(14 * unit, 14 * unit), Offset(20 * unit, 20 * unit), 1.6f * unit)
                }
                "home" -> {
                    val a = Offset(3 * unit, 11 * unit); val b = Offset(11 * unit, 3 * unit)
                    val c = Offset(19 * unit, 11 * unit)
                    drawLine(color, a, b, 1.6f * unit); drawLine(color, b, c, 1.6f * unit)
                    drawRect(color, Offset(6 * unit, 11 * unit), Size(10 * unit, 9 * unit), style = Stroke(1.6f * unit))
                }
                else -> for (y in listOf(5f, 11f, 17f)) drawCircle(color, 1.4f * unit, Offset(11 * unit, y * unit))
            }
        }
    }
}

@Composable
private fun SearchThoughts(items: List<InboxItem>, onDismiss: () -> Unit, onJump: (InboxItem) -> Unit) {
    var query by rememberSaveable { mutableStateOf("") }
    AlertDialog(onDismissRequest = onDismiss, title = { Text("Find a thought") },
        text = {
            Column {
                OutlinedTextField(query, { query = it }, label = { Text("A word you remember") }, singleLine = true)
                LazyColumn(Modifier.heightIn(max = 320.dp), contentPadding = PaddingValues(top = 8.dp)) {
                    items(items.filter { it.local.optString("title").contains(query, true) ||
                        it.local.getString("content").contains(query, true) }, key = { it.id }) { item ->
                        TextButton(onClick = { onJump(item) }) { Text(item.local.getString("content"), maxLines = 2) }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text("Back") } })
}

@Composable
private fun ServerSettings(app: MindVoidApp, onDismiss: () -> Unit) {
    var url by remember { mutableStateOf(app.credentials.url) }
    var password by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    AlertDialog(onDismissRequest = { if (!busy) onDismiss() }, title = { Text("Connect your server") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                Text("Use your phone-reachable HTTPS API base URL, e.g. https://void.example.com/api. Not localhost.")
                OutlinedTextField(url, { url = it }, label = { Text("API base URL") }, singleLine = true, enabled = !busy)
                OutlinedTextField(password, { password = it }, label = { Text("Server password") }, singleLine = true,
                    visualTransformation = PasswordVisualTransformation(), enabled = !busy)
                Text("Password is used once, never saved. Session token is encrypted with Android Keystore. Your void stays bound to its first server.")
                if (BuildConfig.DEBUG) Text("Debug only: HTTP works for an unlocked development server; never for sending passwords.")
                message?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                if (app.credentials.url.isNotEmpty()) TextButton(enabled = !busy, onClick = {
                    try {
                        app.credentials.logout()
                        app.store.status("Signed out. Offline items retained; sign in again to sync.")
                        message = "Session removed. Offline items retained."
                    } catch (failure: Exception) { message = "Sign out failed: ${failure.message}" }
                }) { Text("Remove saved login") }
            }
        },
        confirmButton = {
            Button(enabled = !busy && url.isNotBlank(), onClick = {
                busy = true; message = null
                scope.launch {
                    try {
                        withContext(Dispatchers.IO) {
                            val normalized = Api.normalizeUrl(url)
                            check(app.credentials.url.isEmpty() || app.credentials.url == normalized) {
                                "Export and reconcile before switching servers; this inbox is bound to ${app.credentials.url}"
                            }
                            val connection = Api.login(normalized, password)
                            val snapshot = Api(connection).request("/sync/snapshot")
                            check(snapshot.getInt("protocol") == 1) { "Server needs the native sync backend update" }
                            check(app.store.metadata("server_id").let { it == null || it == snapshot.getString("server_id") }) {
                                "Server database changed; local data retained. Export and reconcile first."
                            }
                            app.credentials.save(connection)
                        }
                        password = ""
                        app.sync()
                        onDismiss()
                    } catch (failure: Exception) {
                        if (failure is CancellationException) throw failure
                        password = ""
                        message = "Connection failed: ${failure.message}"
                    } finally { busy = false }
                }
            }) { Text(if (busy) "Connecting..." else "Connect / sign in") }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = onDismiss) { Text("Close") } })
}
