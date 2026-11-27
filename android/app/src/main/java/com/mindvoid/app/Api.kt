package com.mindvoid.app

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.IOException
import java.security.KeyStore
import java.util.concurrent.TimeUnit
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

data class Connection(val url: String, val token: String?)

class Credentials(context: Context) {
    private val preferences = context.getSharedPreferences("connection", Context.MODE_PRIVATE)
    val url: String get() = preferences.getString("url", "")!!

    private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        return (store.getKey("mindvoid-session", null) as? SecretKey) ?: KeyGenerator.getInstance(
            KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore"
        ).apply {
            init(KeyGenParameterSpec.Builder("mindvoid-session",
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
        }.generateKey()
    }

    @Synchronized
    fun load(): Connection? {
        if (url.isEmpty()) return null
        val encrypted = preferences.getString("token", null) ?: return Connection(url, null)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        val parts = encrypted.split(":")
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, Base64.decode(parts[0], Base64.NO_WRAP)))
        val token = String(cipher.doFinal(Base64.decode(parts[1], Base64.NO_WRAP)), Charsets.UTF_8)
        return Connection(url, token)
    }

    @Synchronized
    fun save(connection: Connection) {
        check(url.isEmpty() || url == connection.url) {
            "This inbox is bound to $url. Export and reconcile your data before connecting a different server."
        }
        val editor = preferences.edit().putString("url", connection.url)
        if (connection.token == null) editor.remove("token")
        else {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE, key())
            editor.putString("token", Base64.encodeToString(cipher.iv, Base64.NO_WRAP) + ":" +
                Base64.encodeToString(cipher.doFinal(connection.token.toByteArray(Charsets.UTF_8)), Base64.NO_WRAP))
        }
        check(editor.commit()) { "Could not save connection credentials" }
    }

    @Synchronized
    fun logout() {
        check(preferences.edit().remove("token").commit()) { "Could not remove session token" }
    }
}

class HttpFailure(val status: Int, val response: JSONObject) :
    IOException("Server HTTP $status: ${response.opt("detail") ?: response}")

class Api(private val connection: Connection) {
    private val client = OkHttpClient.Builder().connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS).callTimeout(45, TimeUnit.SECONDS)
        .followRedirects(false).followSslRedirects(false).build()

    fun request(path: String, payload: JSONObject? = null): JSONObject {
        val request = Request.Builder().url(connection.url + path)
        connection.token?.let { request.header("Authorization", "Bearer $it") }
        if (payload != null) request.post(payload.toString().toRequestBody("application/json".toMediaType()))
        client.newCall(request.build()).execute().use { response ->
            val text = response.body?.string() ?: throw IOException("Server returned an empty response")
            if (!response.isSuccessful) {
                val body = try { JSONObject(text) } catch (_: org.json.JSONException) {
                    JSONObject().put("detail", "Non-JSON error response; check server URL/reverse proxy")
                }
                throw HttpFailure(response.code, body)
            }
            return try { JSONObject(text) } catch (error: org.json.JSONException) {
                throw IOException("Expected the mindVoid API, not an HTML page. Check the API base URL.", error)
            }
        }
    }

    companion object {
        fun normalizeUrl(input: String): String {
            val parsed = input.trim().toHttpUrl()
            require(parsed.username.isEmpty() && parsed.password.isEmpty() &&
                parsed.query == null && parsed.fragment == null) {
                "Use an API base URL without credentials, query, or fragment"
            }
            require(parsed.isHttps || BuildConfig.DEBUG) { "HTTPS is required" }
            return parsed.toString().trimEnd('/')
        }

        fun login(url: String, password: String): Connection {
            val normalized = normalizeUrl(url)
            val api = Api(Connection(normalized, null))
            val required = api.request("/auth/status").getBoolean("auth_required")
            if (!required) return Connection(normalized, null)
            require(normalized.toHttpUrl().isHttps) {
                "Passwords are never sent over HTTP. Configure HTTPS on your server."
            }
            require(password.isNotEmpty()) { "Server requires a password" }
            val token = api.request("/auth/login", JSONObject().put("password", password)).getString("token")
            return Connection(normalized, token)
        }
    }
}
