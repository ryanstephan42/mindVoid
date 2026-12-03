package com.mindvoid.app

import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import org.json.JSONObject
import java.time.Instant
import java.time.ZoneId

private fun actionTime(value: String, zone: String): String =
    Instant.parse(value).atZone(ZoneId.of(zone)).toString()

@Composable
internal fun ActionSummary(action: JSONObject) {
    Text(action.getString("description"))
    action.optJSONObject("destination")?.let { Text(it.optString("label")) }
    val detail = action.getJSONObject("details")
    when (action.getString("kind")) {
        "grocery_item" -> {
            Text("Item: ${detail.getString("name")}")
            Text(if (detail.isNull("quantity")) "No quantity specified" else "Quantity: ${detail.getString("quantity")}")
            if (!detail.isNull("details")) Text("Details: ${detail.getString("details")}")
            Text("Shared grocery item, not an assigned todo.")
        }
        "calendar_event" -> {
            val zone = detail.getString("timezone")
            Text("From: ${actionTime(detail.getString("start_at"), zone)}")
            Text("Until: ${actionTime(detail.getString("end_at"), zone)}")
            Text("Location: ${detail.getString("location").ifEmpty { "None" }}")
            detail.optJSONObject("inferences")?.let { inferred ->
                inferred.optJSONObject("time_of_day")?.let {
                    Text("Inferred ${it.getString("value")}: ${it.getString("reason")}")
                }
                inferred.optJSONObject("duration")?.let {
                    Text("Inferred duration: ${it.getInt("minutes")} minutes. ${it.getString("reason")}")
                }
                Text("If an inferred value is wrong, edit the thought with explicit values and review again.")
            }
            action.optJSONObject("destination")?.optJSONArray("accounts")?.let {
                Text("Recipients: ${it.length()} configured family calendars")
            }
        }
        "budget_entry" -> {
            Text("${detail.getString("amount")} ${detail.getString("currency")} on ${detail.getString("date")}")
            Text("Category: ${detail.getString("category")}")
            Text("Shared expense only; no debt, balance or account adjustment.")
        }
        "github_issue" -> Text("Repository: ${action.getJSONObject("destination").getString("repository")}")
        "reminder" -> Text("Send at: ${actionTime(action.getString("due_at"), detail.getString("timezone"))}")
    }
}
