package com.jarvis.app

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build

/** Restaura o serviço em segundo plano após reinício ou atualização do APK. */
class JarvisBootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (!JarvisBackground.isEnabled(context)) return
        val service = Intent(context, JarvisForegroundService::class.java).apply {
            action = "com.jarvis.app.action.START_FOREGROUND"
        }
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(service)
            } else {
                context.startService(service)
            }
        } catch (_: Exception) {
            // Em boot inicial alguns fabricantes bloqueiam startForegroundService;
            // o usuário pode reativar abrindo o app.
        }
    }
}
