package {{ cookiecutter.org_name_2 }}.{{ cookiecutter.package_name }}

import android.content.ComponentName
import android.content.Intent
import android.content.pm.ResolveInfo
import android.net.Uri
import android.os.Build
import android.provider.Settings
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import org.json.JSONArray
import org.json.JSONObject

/**
 * Ponte nativa síncrona entre Python (Flet) e Android via MethodChannel.
 *
 * O controlador Dart "JarvisNative" (lib/jarvis_native.dart) encaminha as
 * chamadas de page._invoke_method(...) para este canal, devolvendo JSON ao
 * Python. Assim o scan de apps instalados e a abertura pelo componente real
 * não dependem de URL scheme nem de arquivos intermediários.
 */
class MainActivity : FlutterActivity() {

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, CHANNEL)
            .setMethodCallHandler { call, result ->
                try {
                    when (call.method) {
                        "scan" -> result.success(scanApps())
                        "open" -> result.success(openApp(
                            call.argument<String>("package") ?: "",
                            call.argument<String>("component") ?: ""
                        ))
                        "settings" -> result.success(openSettings(
                            call.argument<String>("package") ?: ""
                        ))
                        "start_service" -> result.success(startService())
                        "stop_service" -> result.success(stopService())
                        "alarm" -> result.success(scheduleAlarm(
                            call.argument<String>("seconds")?.toLongOrNull() ?: 0L,
                            call.argument<String>("message") ?: "O timer do Jarvis terminou!"
                        ))
                        else -> result.notImplemented()
                    }
                } catch (e: Exception) {
                    result.error("JARVIS_NATIVE_ERROR", e.message, null)
                }
            }
    }

    private fun ok(message: String = ""): String =
        JSONObject().put("ok", true).put("message", message).toString()

    private fun fail(message: String): String =
        JSONObject().put("ok", false).put("message", message).toString()

    /** Lista apps lançáveis (MAIN/LAUNCHER) com pacote, rótulo e componente de abertura. */
    private fun scanApps(): String {
        val pm = packageManager
        val query = Intent(Intent.ACTION_MAIN, null).addCategory(Intent.CATEGORY_LAUNCHER)
        val resolved: List<ResolveInfo> = pm.queryIntentActivities(query, 0)
        val apps = JSONArray()
        val seen = HashSet<String>()
        for (info in resolved) {
            val pkg = info.activityInfo.packageName
            if (!seen.add(pkg)) continue
            val className = info.activityInfo.name
            val component = ComponentName(pkg, className)
            apps.put(JSONObject()
                .put("package", pkg)
                .put("label", info.loadLabel(pm).toString())
                .put("activity", className)
                .put("component", component.flattenToString()))
        }
        return JSONObject().put("ok", true).put("apps", apps).toString()
    }

    private fun openApp(pkg: String, componentString: String): String {
        if (pkg.isEmpty()) return fail("Pacote vazio")
        val launchIntent: Intent? = if (componentString.isNotEmpty()) {
            val component = ComponentName.unflattenFromString(componentString)
            if (component != null && component.packageName == pkg) {
                Intent(Intent.ACTION_MAIN)
                    .setComponent(component)
                    .addCategory(Intent.CATEGORY_LAUNCHER)
            } else {
                packageManager.getLaunchIntentForPackage(pkg)
            }
        } else {
            packageManager.getLaunchIntentForPackage(pkg)
        }
        if (launchIntent == null) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                try {
                    val sender = packageManager.getLaunchIntentSenderForPackage(pkg)
                    val fillIn = Intent(Intent.ACTION_MAIN)
                        .addCategory(Intent.CATEGORY_LAUNCHER)
                        .setPackage(pkg)
                    startIntentSender(sender, fillIn, 0, 0, 0)
                    return ok("Abrindo $pkg")
                } catch (_: Exception) {
                    // segue para falha
                }
            }
            return fail("Não foi possível obter o intent de lançamento de $pkg")
        }
        launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        startActivity(launchIntent)
        return ok("Abrindo $pkg")
    }

    private fun openSettings(pkg: String): String {
        val target = if (pkg.isEmpty()) packageName else pkg
        val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS)
        intent.data = Uri.fromParts("package", target, null)
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        startActivity(intent)
        return ok("Permissões de $target")
    }

    private fun startService(): String {
        val intent = Intent(this, JarvisForegroundService::class.java)
        intent.action = "com.jarvis.app.action.START_FOREGROUND"
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            startForegroundService(intent)
        } else {
            startService(intent)
        }
        return ok()
    }

    private fun stopService(): String {
        val intent = Intent(this, JarvisForegroundService::class.java)
        intent.action = "com.jarvis.app.action.STOP_FOREGROUND"
        stopService(intent)
        return ok()
    }

    private fun scheduleAlarm(seconds: Long, message: String): String {
        if (seconds <= 0) return fail("Segundos inválidos")
        JarvisBackground.scheduleReminder(this, seconds, message)
        return ok()
    }

    companion object {
        private const val CHANNEL = "jarvis/native"
    }
}
