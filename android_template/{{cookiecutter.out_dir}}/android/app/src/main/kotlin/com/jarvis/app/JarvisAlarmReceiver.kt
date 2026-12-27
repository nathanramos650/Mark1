package com.jarvis.app

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** Recebe os alarmes agendados pelo Jarvis e mostra a notificação do lembrete. */
class JarvisAlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val message = intent.getStringExtra("jarvis_message") ?: "O timer do Jarvis terminou!"
        val id = intent.getIntExtra("jarvis_id", 1002)
        JarvisBackground.showReminder(context, message, id)
    }
}
