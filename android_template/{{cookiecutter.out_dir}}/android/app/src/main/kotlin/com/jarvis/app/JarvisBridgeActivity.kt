package com.jarvis.app

import android.app.Activity
import android.content.Intent
import android.content.pm.ResolveInfo
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.LinkedHashMap
import java.util.Locale

/**
 * Activity ponte nativa do Jarvis para Android.
 *
 * É acionada pelo Flet via `page.launch_url("jarvis://bridge?action=...")` e
 * resolve sem precisar de MethodChannel nem Play Store:
 *
 * - action=open&package=<pkg>   -> getLaunchIntentForPackage(pkg) e startActivity
 * - action=scan                 -> queryIntentActivities(MAIN/LAUNCHER) gravando
 *                                   installed_apps.json no filesDir do app
 * - action=settings&package=<pkg> -> tela de Permissões do Android para aquele app
 * - action=start_service        -> inicia serviço em primeiro plano (Jarvis vive em background)
 * - action=stop_service         -> para o serviço em primeiro plano
 * - action=alarm&seconds=N&message=T -> agenda lembrete no AlarmManager (dispara em segundo plano)
 *
 * Depois de executar, finaliza (finish) para não deixar uma tela visível.
 */
class JarvisBridgeActivity : Activity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val data = intent?.data
        val action = data?.getQueryParameter("action") ?: ""
        val packageName = data?.getQueryParameter("package") ?: ""

        when (action) {
            "open" -> openApp(packageName)
            "scan" -> scanInstalledApps()
            "settings" -> openAppSettings(packageName)
            "start_service" -> startForegroundService()
            "stop_service" -> stopForegroundService()
            "alarm" -> scheduleReminder(
                data?.getQueryParameter("seconds")?.toLongOrNull() ?: 0L,
                data?.getQueryParameter("message") ?: "O timer do Jarvis terminou!"
            )
            else -> {}
        }

        finish()
    }

    private fun openApp(packageName: String) {
        if (packageName.isEmpty()) return
        val pm = packageManager
        var launchIntent = pm.getLaunchIntentForPackage(packageName)

        // Android 12+: getLaunchIntentForPackage pode retornar null se o pacote
        // não estiver visível; tenta getLaunchIntentSenderForPackage como fallback.
        if (launchIntent == null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            try {
                val sender = pm.getLaunchIntentSenderForPackage(packageName)
                launchIntent = Intent().setAction(Intent.ACTION_MAIN)
                    .addCategory(Intent.CATEGORY_LAUNCHER)
                    .setPackage(packageName)
                startIntentSender(sender, launchIntent, 0, 0, 0)
                return
            } catch (_: Exception) {
                // ignora e segue abaixo
            }
        }

        if (launchIntent != null) {
            launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            startActivity(launchIntent)
        }
    }

    private fun scanInstalledApps() {
        val pm = packageManager
        val intent = Intent(Intent.ACTION_MAIN, null)
        intent.addCategory(Intent.CATEGORY_LAUNCHER)
        val apps: List<ResolveInfo> = pm.queryIntentActivities(intent, 0)

        val installedApps = LinkedHashMap<String, String>()
        for (info in apps) {
            val label = info.loadLabel(pm).toString()
            installedApps[info.activityInfo.packageName] = label
        }

        // Grava em filesDir (mesmo UID do processo Python do Flet, sem permissão extra).
        val date = SimpleDateFormat("dd/MM/yyyy HH:mm", Locale.getDefault())
        val lines = mutableListOf<String>()
        lines.add("# Apps instalados no celular - escaneado em ${date.format(Date())}")
        lines.add("# Formato: pacote = nome amigável")
        lines.add("")
        for ((pkg, label) in installedApps.toSortedMap()) {
            lines.add("$pkg = $label")
        }
        val file = File(filesDir, "installed_apps.json")
        file.writeText(lines.joinToString("\n"))
    }

    private fun openAppSettings(packageName: String) {
        if (packageName.isEmpty()) return
        val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS)
        intent.data = Uri.fromParts("package", packageName, null)
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        startActivity(intent)
    }

    private fun startForegroundService() {
        val intent = Intent(this, JarvisForegroundService::class.java)
        intent.action = "com.jarvis.app.action.START_FOREGROUND"
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            startForegroundService(intent)
        } else {
            startService(intent)
        }
    }

    private fun stopForegroundService() {
        val intent = Intent(this, JarvisForegroundService::class.java)
        intent.action = "com.jarvis.app.action.STOP_FOREGROUND"
        stopService(intent)
    }

    private fun scheduleReminder(seconds: Long, message: String) {
        if (seconds > 0) JarvisBackground.scheduleReminder(this, seconds, message)
    }
}
