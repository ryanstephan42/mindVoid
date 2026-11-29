package com.mindvoid.app

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.PackageManager
import android.database.sqlite.SQLiteException
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.view.Gravity
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.lifecycle.Lifecycle
import org.json.JSONObject

class VoiceCaptureActivity : ComponentActivity() {
    private val app get() = application as MindVoidApp
    private lateinit var session: String
    private lateinit var status: TextView
    private lateinit var stop: Button
    private lateinit var retry: Button
    private val handler = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null
    private var attempt = 0
    private var requestCode = 1000
    private var active = false
    private var delegated = false
    private var permissionPending = false
    private var consumed = false
    private var storedThought = false
    private var deadline = 0L
    private val timeout = Runnable { if (active || permissionPending) fail("Speech timed out. No thought was saved.") }

    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            val padding = (24 * resources.displayMetrics.density).toInt()
            setPadding(padding, padding, padding, padding)
        }
        status = TextView(this).apply { textSize = 18f }
        content.addView(status)
        stop = Button(this).apply { text = "Stop listening"; isEnabled = false
            setOnClickListener { recognizer?.stopListening() } }
        content.addView(stop)
        retry = Button(this).apply { text = "Try again"; isEnabled = false; setOnClickListener { begin(true) } }
        content.addView(retry)
        content.addView(Button(this).apply { text = "Close / cancel"; setOnClickListener {
            if (!storedThought) fail("Canceled. No new thought was saved.")
            finish()
        } })
        setContentView(content)
        try { session = saved?.getString("session") ?: app.store.beginVoiceSession() }
        catch (failure: SQLiteException) {
            status.text = "Local storage is unavailable; recording was not started."
            return
        }
        requestCode = saved?.getInt("request", 1000) ?: 1000
        when {
            app.store.metadata("voice_result:$session") != null -> savedFeedback()
            saved?.getBoolean("active") == true && saved.getBoolean("delegated") -> {
                active = true; delegated = true; deadline = saved.getLong("deadline")
                status.text = "Waiting for your phone's speech service. Offline requested; it may use network."
                stop.isEnabled = false; retry.isEnabled = false
                handler.postDelayed(timeout, (deadline - SystemClock.elapsedRealtime()).coerceAtLeast(0).coerceAtMost(45000))
            }
            saved?.getBoolean("permission") == true -> {
                permissionPending = true
                status.text = "Waiting for microphone permission."
            }
            saved != null -> fail("Recording interrupted. Tap Try again; nothing new was saved.")
            app.store.metadata("voice_session")?.let(::JSONObject)?.getString("status") != "active" ->
                fail("Previous recording ended. Tap Try again.")
            else -> begin(false)
        }
    }

    override fun onSaveInstanceState(out: Bundle) {
        if (::session.isInitialized) out.putString("session", session)
        out.putInt("request", requestCode)
        out.putBoolean("active", active); out.putBoolean("delegated", delegated)
        out.putBoolean("permission", permissionPending); out.putLong("deadline", deadline)
        super.onSaveInstanceState(out)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (!active && !permissionPending) try {
            val next = app.store.beginVoiceSession()
            if (!::session.isInitialized || next != session) begin(false)
        } catch (failure: SQLiteException) {
            fail("Local storage is unavailable; recording was not started.", false)
        }
    }

    private fun begin(newSession: Boolean) {
        release()
        try { session = app.store.beginVoiceSession(newSession) }
        catch (failure: SQLiteException) {
            fail("Local storage is unavailable; recording was not started.", false)
            return
        }
        if (app.store.metadata("voice_result:$session") != null) { savedFeedback(); return }
        consumed = false; storedThought = false; attempt++; requestCode++
        retry.isEnabled = false
        if (Build.VERSION.SDK_INT >= 31 && SpeechRecognizer.isOnDeviceRecognitionAvailable(this)) {
            delegated = false
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                permissionPending = true
                status.text = "Allow microphone access for visible on-device voice capture."
                requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 100)
            } else listenOnDevice()
        } else {
            delegated = true
            val intent = speechIntent().putExtra(RecognizerIntent.EXTRA_PROMPT,
                "mindVoid: offline requested; your phone's service may use network")
            if (intent.resolveActivity(packageManager) == null) {
                fail("No phone speech service is available. No thought was saved.")
                return
            }
            status.text = "Phone speech service: offline requested, but it may use network. No audio goes to the mindVoid server."
            active = true; stop.isEnabled = false; armTimeout()
            try { startActivityForResult(intent, requestCode) }
            catch (failure: ActivityNotFoundException) { fail("Speech service became unavailable. No thought was saved.") }
        }
    }

    private fun speechIntent() = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
        .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
        .putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
        .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)

    private fun armTimeout() {
        deadline = SystemClock.elapsedRealtime() + 45000
        handler.removeCallbacks(timeout); handler.postDelayed(timeout, 45000)
    }

    private fun listenOnDevice() {
        if (Build.VERSION.SDK_INT < 31) { fail("On-device speech is unavailable."); return }
        val token = attempt
        status.text = "Listening on-device. Speak a thought, then stop or pause."
        active = true; stop.isEnabled = true; armTimeout()
        try {
            val speech = SpeechRecognizer.createOnDeviceSpeechRecognizer(this)
            recognizer = speech
            speech.apply {
                setRecognitionListener(object : RecognitionListener {
                    override fun onReadyForSpeech(params: Bundle?) {}
                    override fun onBeginningOfSpeech() {}
                    override fun onRmsChanged(rmsdB: Float) {}
                    override fun onBufferReceived(buffer: ByteArray?) {}
                    override fun onEndOfSpeech() { if (token == attempt && active) {
                        status.text = "Transcribing on-device..."; stop.isEnabled = false
                    } }
                    override fun onError(error: Int) { if (token == attempt && active) fail(
                        "On-device speech failed (code $error). No thought was saved; no network fallback was used.") }
                    override fun onResults(results: Bundle?) { if (token == attempt && active)
                        accept(results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()) }
                    override fun onPartialResults(partialResults: Bundle?) {}
                    override fun onEvent(eventType: Int, params: Bundle?) {}
                })
                startListening(speechIntent())
            }
        } catch (failure: SecurityException) { fail("Microphone access was denied. No thought was saved.") }
        catch (failure: UnsupportedOperationException) { fail("On-device speech became unavailable. No network fallback was used.") }
        catch (failure: IllegalStateException) { fail("Speech could not start. No thought was saved.") }
    }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<String>, grants: IntArray) {
        super.onRequestPermissionsResult(code, permissions, grants)
        if (code != 100 || !permissionPending || consumed) return
        permissionPending = false
        if (grants.firstOrNull() != PackageManager.PERMISSION_GRANTED) {
            fail("Microphone permission denied. No thought was saved.")
        } else if (!lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) {
            fail("Capture is not visible; recording was not started. No thought was saved.")
        } else listenOnDevice()
    }

    public override fun onActivityResult(code: Int, result: Int, data: Intent?) {
        super.onActivityResult(code, result, data)
        if (code != requestCode || !delegated || !active || consumed) return
        if (result != RESULT_OK) fail("Speech canceled or failed. No thought was saved.")
        else accept(data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)?.firstOrNull())
    }

    private fun accept(words: String?) {
        if (consumed) return
        consumed = true
        val text = words?.trim()
        if (text.isNullOrBlank() || text.length > 10000) {
            fail("No usable final transcription was returned. No thought was saved."); return
        }
        release()
        try {
            val camera = app.store.metadata("camera")?.let(VoidCamera::parse) ?: VoidCamera()
            val count = app.store.list().count { !it.deleted }
            app.store.save(null, "", text, false, position = newThoughtPosition(camera, count), voiceSession = session)
        } catch (failure: SQLiteException) {
            fail("Local storage failed; no save was confirmed. ${failure.message}", false); return
        } catch (failure: IllegalStateException) {
            fail("Capture was not saved: ${failure.message}", false); return
        } catch (failure: IllegalArgumentException) {
            fail("Invalid capture: ${failure.message}", false); return
        }
        savedFeedback()
        try { app.sync(followUp = true) }
        catch (failure: IllegalStateException) {
            status.text = "Thought saved locally, but sync could not be queued. Open mindVoid to retry: ${failure.message}"
        }
    }

    private fun savedFeedback() {
        consumed = true; storedThought = true; release()
        status.text = "Thought saved locally. Sync and processing are queued under your current approval policy; offline delivery will wait."
        retry.isEnabled = false; stop.isEnabled = false
    }

    private fun fail(message: String, cancel: Boolean = true) {
        consumed = true; release(); permissionPending = false
        status.text = message; retry.isEnabled = true; stop.isEnabled = false
        if (cancel && ::session.isInitialized) try { app.store.cancelVoiceSession(session) }
        catch (failure: SQLiteException) { status.append("\nCould not persist cancellation: ${failure.message}") }
    }

    private fun release(finishDelegate: Boolean = true) {
        attempt++
        handler.removeCallbacks(timeout)
        recognizer?.cancel(); recognizer?.destroy(); recognizer = null
        if (finishDelegate && active && delegated) finishActivity(requestCode)
        active = false
    }

    override fun onDestroy() {
        release(finishDelegate = !isChangingConfigurations)
        if (isFinishing && ::session.isInitialized) try { app.store.cancelVoiceSession(session) }
        catch (failure: SQLiteException) { android.util.Log.e("MindVoidVoice", "Could not persist recording cancellation", failure) }
        super.onDestroy()
    }

    override fun onStop() {
        if (active && !delegated && !isChangingConfigurations) {
            fail("Recording stopped when capture left the screen. No thought was saved.")
        }
        super.onStop()
    }
}
