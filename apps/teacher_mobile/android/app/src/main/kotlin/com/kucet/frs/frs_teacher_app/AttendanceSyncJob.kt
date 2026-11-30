package com.kucet.frs.frs_teacher_app

import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.os.Handler
import android.os.Looper
import io.flutter.FlutterInjector
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.embedding.engine.dart.DartExecutor
import io.flutter.plugin.common.MethodChannel
import java.util.concurrent.TimeUnit

/** JobScheduler persists this network-constrained job across process death and reboot. */
class AttendanceSyncJob : JobService() {
    companion object {
        private const val CHANNEL = "com.kucet.frs/background_sync"
        private const val JOB_ID = 7301
        private var uiEngine: FlutterEngine? = null
        private var active: AttendanceSyncJob? = null

        fun attach(context: Context, engine: FlutterEngine) {
            // JobService and FlutterActivity callbacks share the main looper.
            // Tear down any headless writer before the UI opens its journal.
            active?.finish(true)
            uiEngine = engine
            val scheduler = context.getSystemService(Context.JOB_SCHEDULER_SERVICE) as JobScheduler
            MethodChannel(engine.dartExecutor.binaryMessenger, CHANNEL).setMethodCallHandler { call, result ->
                when (call.method) {
                    "schedule" -> {
                        val job = JobInfo.Builder(JOB_ID, ComponentName(context, AttendanceSyncJob::class.java))
                            .setPersisted(true)
                            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                            .setPeriodic(TimeUnit.MINUTES.toMillis(15))
                            .build()
                        if (scheduler.allPendingJobs.any { it.id == JOB_ID } ||
                            scheduler.schedule(job) == JobScheduler.RESULT_SUCCESS) {
                            result.success(null)
                        } else {
                            result.error("JOB_UNAVAILABLE", "Android declined attendance synchronization", null)
                        }
                    }
                    "cancel" -> {
                        scheduler.cancel(JOB_ID)
                        result.success(null)
                    }
                    else -> result.notImplemented()
                }
            }
        }

        fun detach(engine: FlutterEngine) {
            if (uiEngine === engine) {
                active?.finish(true)
                uiEngine = null
            }
        }
    }

    private var parameters: JobParameters? = null
    private var headless: FlutterEngine? = null
    private val handler = Handler(Looper.getMainLooper())
    private val timeout = Runnable { finish(true) }

    override fun onStartJob(params: JobParameters): Boolean {
        parameters = params
        active = this
        handler.postDelayed(timeout, TimeUnit.MINUTES.toMillis(2))
        val ui = uiEngine
        if (ui != null) {
            MethodChannel(ui.dartExecutor.binaryMessenger, CHANNEL).invokeMethod("run", null,
                object : MethodChannel.Result {
                    override fun success(result: Any?) = complete(params, false)
                    override fun error(code: String, message: String?, details: Any?) = complete(params, true)
                    override fun notImplemented() = complete(params, true)
                })
        } else {
            try {
                val engine = FlutterEngine(applicationContext)
                headless = engine
                MethodChannel(engine.dartExecutor.binaryMessenger, CHANNEL).setMethodCallHandler { call, result ->
                    if (call.method == "finished") {
                        result.success(null)
                        handler.post { complete(params, call.arguments == true) }
                    } else {
                        result.notImplemented()
                    }
                }
                val bundle = FlutterInjector.instance().flutterLoader().findAppBundlePath()
                engine.dartExecutor.executeDartEntrypoint(DartExecutor.DartEntrypoint(bundle, "syncAttendanceInBackground"))
            } catch (e: RuntimeException) {
                handler.post { complete(params, true) }
            }
        }
        return true
    }

    private fun complete(params: JobParameters, retry: Boolean) {
        if (parameters === params) finish(retry)
    }

    private fun release() {
        handler.removeCallbacks(timeout)
        headless?.destroy()
        headless = null
        parameters = null
        if (active === this) active = null
    }

    private fun finish(retry: Boolean) {
        val params = parameters ?: return
        release()
        jobFinished(params, retry)
    }

    override fun onStopJob(params: JobParameters): Boolean {
        release()
        return true
    }
}
