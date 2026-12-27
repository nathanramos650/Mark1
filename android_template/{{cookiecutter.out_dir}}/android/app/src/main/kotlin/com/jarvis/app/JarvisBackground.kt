package com.jarvis.app

import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.SystemClock
import java.util.concurrent.atomic.AtomicInteger

/** Utilitários nativos do modo de segundo plano do Jarvis. */
object JarvisBackground {
    const val PREF_FILE = "jarvis_background"
    const val PREF_ENABLED = "foreground_enabled"
    const val CHANNEL_SERVICE = "jarvis_foreground"
    const val CHANNEL_REMINDERS = "jarvis_reminders"
    private const val EXTRA_MESSAGE = "jarvis_message"
    private val nextId = AtomicInteger(2000)

    fun isEnabled(context: Context): Boolean =
        context.getSharedPreferences(PREF_FILE, Context.MODE_PRIVATE)
            .getBoolean(PREF_ENABLED, false)

    fun setEnabled(context: Context, enabled: Boolean) {
        context.getSharedPreferences(PREF_FILE, Context.MODE_PRIVATE)
            .edit().putBoolean(PREF_ENABLED, enabled).apply()
    }

    fun ensureChannels(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val manager = context.getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager ?: return
        val service = NotificationChannel(
            CHANNEL_SERVICE, "Jarvis em execução", NotificationManager.IMPORTANCE_LOW
        ).apply { description = "Mantém o Jarvis ativo em segundo plano." }
        val reminders = NotificationChannel(
            CHANNEL_REMINDERS, "Lembretes do Jarvis", NotificationManager.IMPORTANCE_HIGH
        ).apply { description = "Avisos e timers criados pelo Jarvis." }
        manager.createNotificationChannel(service)
        manager.createNotificationChannel(reminders)
    }

    fun openAppPendingIntent(context: Context): PendingIntent {
        val intent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val flags = (if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            PendingIntent.FLAG_IMMUTABLE
        } else {
            0
        }) or PendingIntent.FLAG_UPDATE_CURRENT
        return PendingIntent.getActivity(context, 0, intent, flags)
    }

    /** Agenda um lembrete que dispara mesmo com o app em segundo plano ou tela bloqueada. */
    fun scheduleReminder(context: Context, seconds: Long, message: String) {
        val manager = context.getSystemService(Context.ALARM_SERVICE) as? AlarmManager ?: return
        ensureChannels(context)
        val id = nextId.getAndIncrement()
        val intent = Intent(context, JarvisAlarmReceiver::class.java)
            .putExtra(EXTRA_MESSAGE, message)
            .putExtra("jarvis_id", id)
        val flags = (if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            PendingIntent.FLAG_IMMUTABLE
        } else {
            0
        }) or PendingIntent.FLAG_UPDATE_CURRENT
        val pending = PendingIntent.getBroadcast(context, id, intent, flags)
        val triggerAt = SystemClock.elapsedRealtime() + seconds.coerceIn(1L, 86400L) * 1000L
        // setAndAllowWhileIdle não exige SCHEDULE_EXACT_ALARM e funciona em Doze.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            manager.setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, triggerAt, pending)
        } else {
            manager.set(AlarmManager.ELAPSED_REALTIME_WAKEUP, triggerAt, pending)
        }
    }

    fun showReminder(context: Context, message: String, id: Int) {
        ensureChannels(context)
        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(context, CHANNEL_REMINDERS)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(context)
        }
        val notification = builder
            .setSmallIcon(android.R.mipmap.sym_def_app_icon)
            .setContentTitle("Jarvis ⏰")
            .setContentText(message)
            .setStyle(Notification.BigTextStyle().bigText(message))
            .setContentIntent(openAppPendingIntent(context))
            .setAutoCancel(true)
            .setPriority(Notification.PRIORITY_HIGH)
            .build()
        val manager = context.getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager ?: return
        manager.notify(id, notification)
    }
}
