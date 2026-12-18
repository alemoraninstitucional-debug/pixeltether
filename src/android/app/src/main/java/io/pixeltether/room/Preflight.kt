package io.pixeltether.room

import android.app.Activity
import android.app.ActivityManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.PowerManager
import android.provider.Settings
import com.google.android.material.dialog.MaterialAlertDialogBuilder

/** Checks done before a room opens: capability of the phone and battery optimization. */
object Preflight {
    data class Cap(val cores: Int, val ramGb: Double, val jit: Boolean) {
        val weak get() = cores < 4 || ramGb < 3.0 || !jit
    }

    fun capability(ctx: Context): Cap {
        val mi = ActivityManager.MemoryInfo()
        ctx.getSystemService(ActivityManager::class.java).getMemoryInfo(mi)
        return Cap(Runtime.getRuntime().availableProcessors(), mi.totalMem / 1073741824.0, NativeHost.jitProbe())
    }

    /** a weak phone gets a popup recommending a single console; a capable one sees nothing */
    fun capabilityStep(a: Activity, next: () -> Unit) {
        val c = capability(a)
        if (!c.weak) { next(); return }
        var msg = a.getString(R.string.weak_msg, c.cores, c.ramGb)
        if (!c.jit) msg += "\n" + a.getString(R.string.weak_nojit)
        MaterialAlertDialogBuilder(a).setTitle(R.string.weak_title).setMessage(msg)
            .setPositiveButton(R.string.weak_open) { _, _ -> next() }
            .setNegativeButton(android.R.string.cancel, null).showPad()
    }

    fun ignoringBattery(ctx: Context) =
        ctx.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(ctx.packageName)

    /** first room open only: explain, offer the system exemption and the app settings page */
    fun batteryStep(a: Activity, force: Boolean, next: () -> Unit) {
        if (force && ignoringBattery(a)) {
            // Android's exemption is already granted, so its system dialog would not open again (field: iQOO 13,
            // the button "did nothing"). Say so and point to the maker's own background limits, which Android's
            // exemption does not cover.
            MaterialAlertDialogBuilder(a).setTitle(R.string.battery_title)
                .setMessage(a.getString(R.string.battery_already) + "\n\n" + a.getString(R.string.battery_oem))
                .setPositiveButton(R.string.battery_settings) { _, _ -> next(); appSettings(a) }
                .setNegativeButton(android.R.string.ok) { _, _ -> next() }.showPad()
            return
        }
        if (ignoringBattery(a) || (!force && RoomPrefs.batteryAsked(a))) { next(); return }
        RoomPrefs.setBatteryAsked(a)
        MaterialAlertDialogBuilder(a).setTitle(R.string.battery_title)
            .setMessage(a.getString(R.string.battery_msg) + "\n\n" + a.getString(R.string.battery_oem))
            .setPositiveButton(R.string.battery_allow) { _, _ ->
                next()
                try {
                    a.startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                        Uri.parse("package:${a.packageName}")))
                } catch (_: Exception) { appSettings(a) }
            }
            .setNeutralButton(R.string.battery_settings) { _, _ -> next(); appSettings(a) }
            .setNegativeButton(R.string.battery_later) { _, _ -> next() }.showPad()
    }

    fun appSettings(a: Activity) {
        try {
            a.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${a.packageName}")))
        } catch (_: Exception) {}
    }
}
