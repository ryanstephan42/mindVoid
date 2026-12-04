package com.mindvoid.app

import android.content.Intent
import android.database.sqlite.SQLiteException
import android.os.BadParcelableException
import android.os.Bundle
import android.view.Gravity
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity
import org.json.JSONObject

class ShareCaptureActivity : ComponentActivity() {
    private val app get() = application as MindVoidApp
    private var session: String? = null
    private var consumed = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            val padding = (20 * resources.displayMetrics.density).toInt()
            setPadding(padding, padding, padding, padding)
            setBackgroundColor(android.graphics.Color.rgb(15, 19, 27))
        }
        val status = TextView(this).apply { text = "Save to mindVoid"; textSize = 20f
            setTextColor(android.graphics.Color.WHITE) }
        column.addView(status)
        val save = Button(this).apply { text = "Save thought"; isEnabled = false }
        try {
            val (title, text) = sharedText(intent)
            session = savedInstanceState?.getString("session") ?: app.store.beginShareSession(title, text)
            column.addView(ScrollView(this).apply {
                addView(TextView(this@ShareCaptureActivity).apply {
                    this.text = if (title.isBlank()) text else "$title\n\n$text"
                    textSize = 16f
                    setTextColor(android.graphics.Color.WHITE)
                    setTextIsSelectable(true)
                })
            }, LinearLayout.LayoutParams(-1, 0, 1f))
            column.addView(TextView(this).apply {
                setTextColor(android.graphics.Color.LTGRAY)
                this.text = "Save stores this text locally, then syncs it through your thought pipeline. " +
                    if (app.store.metadata("auto_approval")?.let(::JSONObject)?.optBoolean("effective") == true)
                        "Your selected automatic action kinds are ON for new thoughts. Possible duplicates still need review. Agent kickoff stays manual."
                    else "Your current server action policy applies; nothing is sent by opening this preview."
            })
            val receipt = JSONObject(app.store.metadata("share_session:$session")!!)
            consumed = receipt.getString("status") == "saved"
            save.isEnabled = !consumed
            if (consumed) status.text = "This share was already saved"
            save.setOnClickListener {
                if (consumed) return@setOnClickListener
                try {
                    val camera = app.store.metadata("camera")?.let(VoidCamera::parse) ?: VoidCamera()
                    app.store.save(null, title, text, false, shareSession = session,
                        position = newThoughtPosition(camera, app.store.list().count { !it.deleted }))
                    consumed = true
                    save.isEnabled = false
                    status.text = "Saved locally; sync queued. Processing may wait while offline."
                    try { app.sync(followUp = true) }
                    catch (_: IllegalStateException) {
                        status.text = "Saved locally, but sync could not be queued. Open mindVoid to retry."
                        return@setOnClickListener
                    }
                    finish()
                } catch (_: SQLiteException) {
                    status.text = "Local storage failed; no save confirmed. Try Save again."
                } catch (failure: IllegalStateException) {
                    status.text = failure.message ?: "Share could not be saved."
                } catch (failure: IllegalArgumentException) {
                    status.text = failure.message ?: "Invalid shared text."
                }
            }
        } catch (_: BadParcelableException) {
            status.text = "Invalid share. Only plain text and links are supported."
        } catch (_: ClassCastException) {
            status.text = "Invalid share. Only plain text and links are supported."
        } catch (failure: IllegalArgumentException) {
            status.text = failure.message ?: "Unsupported share."
        } catch (_: SQLiteException) {
            status.text = "Local storage is unavailable; nothing was saved."
        }

        column.addView(save)
        column.addView(Button(this).apply { text = "Cancel"; setOnClickListener { finish() } })
        setContentView(column)
        window.setGravity(Gravity.BOTTOM)
        window.setLayout(WindowManager.LayoutParams.MATCH_PARENT,
            (resources.displayMetrics.heightPixels * 0.65f).toInt())
        setFinishOnTouchOutside(true)
    }

    override fun onSaveInstanceState(outState: Bundle) {
        session?.let { outState.putString("session", it) }
        super.onSaveInstanceState(outState)
    }

    override fun onDestroy() {
        if (isFinishing && !consumed) session?.let {
            try { app.store.cancelShareSession(it) }
            catch (_: SQLiteException) { android.util.Log.e("MindVoidShare", "Share cancellation could not be persisted") }
        }
        super.onDestroy()
    }

    companion object {
        internal fun sharedText(intent: Intent): Pair<String, String> {
            require(intent.action == Intent.ACTION_SEND && intent.type == "text/plain") {
                "Only a single plain-text or link share is supported."
            }
            require(!intent.hasExtra(Intent.EXTRA_STREAM) &&
                (intent.clipData?.let { clip -> (0 until clip.itemCount).all { clip.getItemAt(it).uri == null } } != false)) {
                "Files and images are not supported. Share text or a link instead."
            }
            val title = intent.getStringExtra(Intent.EXTRA_SUBJECT)?.trim().orEmpty()
            val text = intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString()?.trim().orEmpty()
            require(title.length <= 200 && text.isNotBlank() && text.length <= 10000) {
                "Shared text must contain 1-10,000 characters, with a title of at most 200."
            }
            return title to text
        }
    }
}
