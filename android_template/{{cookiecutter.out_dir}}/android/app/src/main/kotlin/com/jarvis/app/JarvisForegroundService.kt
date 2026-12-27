package com.jarvis.app

import android.app.Notification
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder

/**
 * Serviço em primeiro plano do Jarvis.
 *
 * Mantém o processo do app vivo quando o usuário sai da tela (abre outro app,
 * bloqueia o celular, etc.) com uma notificação persistente que abre o Jarvis.
 * Lembretes/timers são agendados no AlarmManager por JarvisBackground, para
 * disparar mesmo que a engine Flutter/Python esteja pausada.
 *
 * Iniciado via jarvis://bridge?action=start_service (ou no boot, pelo
 * JarvisBootReceiver) e parado via action=stop_service.
 */
class JarvisForegroundService : Service() {

    private val NOTIFICATION_ID = 1001

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            "com.jarvis.app.action.START_FOREGROUND" -> startForegroundInternal()
            "com.jarvis.app.action.STOP_FOREGROUND" -> {
                JarvisBackground.setEnabled(applicationContext, false)
                @Suppress("DEPRECATION")
                stopForeground(true)
                stopSelf()
            }
        }
        return START_STICKY
    }

    private fun startForegroundInternal() {
        JarvisBackground.setEnabled(applicationContext, true)
        JarvisBackground.ensureChannels(applicationContext)

        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(applicationContext, JarvisBackground.CHANNEL_SERVICE)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(applicationContext)
        }
        val notification = builder
            .setSmallIcon(android.R.mipmap.sym_def_app_icon)
            .setContentTitle("Jarvis")
            .setContentText("O Jarvis está rodando em segundo plano.")
            .setContentIntent(JarvisBackground.openAppPendingIntent(applicationContext))
            .setOngoing(true)
            .setPriority(Notification.PRIORITY_LOW)
            .setCategory(Notification.CATEGORY_SERVICE)
            .build()

        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(
                    NOTIFICATION_ID,
                    notification,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
                )
            } else {
                startForeground(NOTIFICATION_ID, notification)
            }
        } catch (_: Exception) {
            // Em alguns fabricantes o tipo dataSync exige permissão adicional;
            // tenta sem tipo para não derrubar o processo.
            try {
                startForeground(NOTIFICATION_ID, notification)
            } catch (_: Exception) {
                stopSelf()
            }
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null
}
