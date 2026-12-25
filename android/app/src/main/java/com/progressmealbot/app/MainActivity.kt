package com.progressmealbot.app

import android.os.Bundle
import android.util.Log
import android.widget.Button
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONObject
import java.util.concurrent.Executors

class MainActivity : AppCompatActivity() {

    private val executor = Executors.newSingleThreadExecutor()

    private lateinit var statusView: TextView
    private lateinit var detailsView: TextView
    private lateinit var reportView: TextView
    private lateinit var runButton: Button

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        statusView = findViewById(R.id.tv_status)
        detailsView = findViewById(R.id.tv_details)
        reportView = findViewById(R.id.tv_report)
        runButton = findViewById(R.id.btn_run_smoke)

        runButton.setOnClickListener { runSmokeTest() }
        runSmokeTest()
    }

    override fun onDestroy() {
        executor.shutdownNow()
        super.onDestroy()
    }

    private fun runSmokeTest() {
        runButton.isEnabled = false
        statusView.text = getString(R.string.status_running)
        detailsView.text = ""
        reportView.text = ""

        val filesPath = filesDir.absolutePath
        executor.execute {
            try {
                if (!Python.isStarted()) {
                    Python.start(AndroidPlatform(applicationContext))
                }
                val py = Python.getInstance()
                val raw = py.getModule("android_runner")
                    .callAttr("run_phase1_smoke_test", filesPath)
                    .toString()
                val json = JSONObject(raw)
                val ok = json.optBoolean("ok", false)
                val summary = buildString {
                    appendLine("Python: ${json.optString("python_version")}")
                    appendLine("PyYAML: ${json.optString("yaml_version")}")
                    appendLine("SQLite: ${json.optString("sqlite_version")}")
                    appendLine("Timezone: ${json.optString("timezone")} (${json.optString("local_now")})")
                    appendLine("Next 00:05 run: ${json.optString("next_run")}")
                    appendLine("Arabic date check: ${json.optJSONArray("date_parse_sample")}")
                    appendLine("DB runs / history: ${json.optInt("db_runs_count")} / ${json.optInt("db_history_count")}")
                    appendLine("FakePortal status: ${json.optString("run_status")}")
                    appendLine("Real confirm calls: ${json.optInt("confirm_calls")}")
                    append("Reused modules: ${json.optJSONArray("reused_modules")?.length() ?: 0}")
                }
                val report = json.optString("report")
                Log.i(TAG, "PHASE1_SMOKE_RESULT=$raw")
                runOnUiThread {
                    statusView.text = if (ok) {
                        getString(R.string.status_pass)
                    } else {
                        getString(R.string.status_fail)
                    }
                    detailsView.text = summary
                    reportView.text = report
                    runButton.isEnabled = true
                }
            } catch (t: Throwable) {
                Log.e(TAG, "PHASE1_SMOKE_ERROR", t)
                runOnUiThread {
                    statusView.text = getString(R.string.status_fail)
                    detailsView.text = "${t.javaClass.simpleName}: ${t.message}"
                    runButton.isEnabled = true
                }
            }
        }
    }

    companion object {
        private const val TAG = "ProgressMealBot"
    }
}
