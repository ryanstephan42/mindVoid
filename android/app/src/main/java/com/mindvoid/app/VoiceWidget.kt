package com.mindvoid.app

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.widget.RemoteViews
import android.widget.Toast

class VoiceWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        ids.forEach { id -> manager.updateAppWidget(id, views(context, id)) }
    }

    companion object {
        fun views(context: Context, id: Int): RemoteViews {
            val intent = Intent(context, VoiceCaptureActivity::class.java)
                .setAction("com.mindvoid.app.VOICE_CAPTURE")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            return RemoteViews(context.packageName, R.layout.voice_widget).apply {
                setOnClickPendingIntent(R.id.voice_button, PendingIntent.getActivity(context, id, intent,
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE))
            }
        }

        fun requestPin(context: Context) {
            val manager = AppWidgetManager.getInstance(context)
            val message = if (!manager.isRequestPinAppWidgetSupported) {
                "Add through your home screen's Widgets menu: mindVoid - Voice thought."
            } else if (manager.requestPinAppWidget(ComponentName(context, VoiceWidget::class.java), null, null)) {
                "Confirm Add in your launcher. The widget requests a 1x1 cell."
            } else "Your launcher declined the widget request. Nothing was added."
            Toast.makeText(context, message, Toast.LENGTH_LONG).show()
        }
    }
}
