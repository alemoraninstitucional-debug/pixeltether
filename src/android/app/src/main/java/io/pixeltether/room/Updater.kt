package io.pixeltether.room

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import android.content.pm.SigningInfo
import android.os.Build
import android.os.Handler
import android.os.Looper
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.math.BigInteger
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean
import javax.net.ssl.HttpsURLConnection

/**
 * Self-updater for PixelTether Room.
 *
 * Checks public GitHub releases of alemoraninstitucional-debug/pixeltether whose tag starts with "android-v",
 * verifies the downloaded APK's size, SHA-256 (from GitHub's asset digest or the release body) and signing
 * certificate against the installed app, and commits a PackageInstaller session so the user confirms the update.
 */
object Updater {
    private const val REPO = "alemoraninstitucional-debug/pixeltether"
    private const val TAG_PREFIX = "android-v"
    private const val TAGS_URL = "https://api.github.com/repos/$REPO/git/matching-refs/tags/$TAG_PREFIX"
    private const val RELEASE_URL = "https://api.github.com/repos/$REPO/releases/tags/"
    private const val MAX_TAGS = 3
    private val TAG_RE = Regex("\"refs/tags/$TAG_PREFIX([^\"]+)\"")
    private const val USER_AGENT = "PixelTether-Room-updater"
    private const val ACCEPT_GITHUB = "application/vnd.github+json"
    private const val CONNECT_TIMEOUT_MS = 10_000
    private const val READ_TIMEOUT_MS = 20_000
    private const val MAX_REDIRECTS = 5
    private const val MAX_APK_BYTES = 200L * 1024L * 1024L

    private const val PREFS_NAME = "updater"
    private const val KEY_LAST_CHECK = "last_check_ms"
    private const val CHECK_INTERVAL_MS = 6L * 60L * 60L * 1000L

    private val DIGEST_RE = Regex("^sha256:([0-9a-fA-F]{64})$")
    private val BODY_SHA_RE = Regex("^sha256\\s+([0-9a-fA-F]{64})\\s+(.+)$")
    private val SAFE_FILE_RE = Regex("[^0-9A-Za-z._-]")

    data class SemVer(
        val major: Int,
        val minor: Int,
        val patch: Int,
        val preRelease: List<String> = emptyList(),
        val raw: String = "$major.$minor.$patch"
    ) : Comparable<SemVer> {

        override fun compareTo(other: SemVer): Int {
            if (major != other.major) return major.compareTo(other.major)
            if (minor != other.minor) return minor.compareTo(other.minor)
            if (patch != other.patch) return patch.compareTo(other.patch)
            if (preRelease.isEmpty() && other.preRelease.isEmpty()) return 0
            if (preRelease.isEmpty()) return 1
            if (other.preRelease.isEmpty()) return -1
            val n = minOf(preRelease.size, other.preRelease.size)
            for (i in 0 until n) {
                val a = preRelease[i]
                val b = other.preRelease[i]
                if (a == b) continue
                val aNum = a.all { it in '0'..'9' }
                val bNum = b.all { it in '0'..'9' }
                return when {
                    aNum && bNum -> BigInteger(a).compareTo(BigInteger(b))
                    aNum -> -1
                    bNum -> 1
                    else -> a.compareTo(b)
                }
            }
            return preRelease.size.compareTo(other.preRelease.size)
        }

        companion object {
            private val RE = Regex("^(\\d+)\\.(\\d+)\\.(\\d+)(?:-([0-9A-Za-z.-]+))?(?:\\+[0-9A-Za-z.-]+)?$")

            fun parse(s: String): SemVer? {
                val trimmed = s.trim()
                val m = RE.matchEntire(trimmed) ?: return null
                val maj = m.groupValues[1].toIntOrNull() ?: return null
                val min = m.groupValues[2].toIntOrNull() ?: return null
                val pat = m.groupValues[3].toIntOrNull() ?: return null
                val preStr = m.groupValues[4]
                val pre = if (preStr.isEmpty()) {
                    emptyList()
                } else {
                    val parts = preStr.split('.')
                    if (parts.any { it.isEmpty() }) return null
                    parts
                }
                return SemVer(maj, min, pat, pre, trimmed.substringBefore('+'))
            }
        }
    }

    data class ReleaseInfo(
        val tag: String,
        val version: SemVer,
        val name: String,
        val apkName: String,
        val downloadUrl: String,
        val expectedSize: Long,
        val expectedSha256: String
    )

    sealed class CheckResult {
        data class Available(val release: ReleaseInfo) : CheckResult()
        object UpToDate : CheckResult()
        data class Unverified(val version: String) : CheckResult()
        data class Error(val detail: String) : CheckResult()
    }

    enum class Stage { DOWNLOADING, VERIFYING, INSTALLING }

    sealed class DownloadError {
        object Cancelled : DownloadError()
        object RoomActive : DownloadError()
        object PermissionRequired : DownloadError()
        object VerifyFailed : DownloadError()
        object InvalidApk : DownloadError()
        object DifferentSigner : DownloadError()
        data class Failed(val detail: String) : DownloadError()
    }

    interface DownloadCallback {
        fun onProgress(stage: Stage, percent: Int)
        fun onCommitted()
        fun onError(error: DownloadError)
    }

    data class InstallResult(val success: Boolean, val cancelled: Boolean, val detail: String?)

    interface InstallListener {
        fun onInstallUserActionStarted()
        fun onInstallFinished(result: InstallResult)
    }

    private val main by lazy { Handler(Looper.getMainLooper()) }
    private val checkLock = Any()
    private var checkInFlight = false
    private val checkWaiters = mutableListOf<(CheckResult) -> Unit>()
    private val installing = AtomicBoolean(false)

    @Volatile var availableRelease: ReleaseInfo? = null
        private set
    @Volatile var autoPromptedKey: String? = null
    @Volatile var installListener: InstallListener? = null
    @Volatile private var pendingInstallResult: InstallResult? = null

    fun isRoomActive(): Boolean = RoomService.running ||
        RoomState.phase == RoomState.Phase.OPENING ||
        RoomState.phase == RoomState.Phase.OPEN ||
        RoomState.phase == RoomState.Phase.PLAYING

    fun shouldAutoCheck(ctx: Context): Boolean {
        if (isRoomActive()) return false
        val last = ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).getLong(KEY_LAST_CHECK, 0L)
        val now = System.currentTimeMillis()
        return now < last || (now - last) >= CHECK_INTERVAL_MS
    }

    private fun markChecked(ctx: Context) {
        ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putLong(KEY_LAST_CHECK, System.currentTimeMillis())
            .apply()
    }

    fun updatesDir(ctx: Context): File = File(ctx.cacheDir, "updates")

    fun clearDownloads(ctx: Context) {
        val dir = updatesDir(ctx)
        dir.listFiles()?.forEach { f ->
            try { f.delete() } catch (_: Exception) {}
        }
    }

    fun consumePendingInstallResult(): InstallResult? {
        val r = pendingInstallResult
        pendingInstallResult = null
        return r
    }

    fun check(ctx: Context, onResult: (CheckResult) -> Unit) {
        val appCtx = ctx.applicationContext
        val startNew: Boolean
        synchronized(checkLock) {
            checkWaiters += onResult
            if (checkInFlight) {
                startNew = false
            } else {
                checkInFlight = true
                startNew = true
            }
        }
        if (!startNew) return

        Thread {
            if (!installing.get()) clearDownloads(appCtx)
            markChecked(appCtx)
            val result = try {
                fetchAndParseReleases()
            } catch (e: Exception) {
                val detail = e.message?.takeIf { it.isNotBlank() } ?: e.javaClass.simpleName
                CheckResult.Error(detail)
            }
            when (result) {
                is CheckResult.Available -> availableRelease = result.release
                is CheckResult.UpToDate, is CheckResult.Unverified -> availableRelease = null
                is CheckResult.Error -> {}
            }
            val waiters: List<(CheckResult) -> Unit>
            synchronized(checkLock) {
                waiters = checkWaiters.toList()
                checkWaiters.clear()
                checkInFlight = false
            }
            main.post { waiters.forEach { it(result) } }
        }.start()
    }

    private fun fetchAndParseReleases(): CheckResult = findUpdate(BuildConfig.VERSION_NAME) { url ->
        val conn = openHttps(url, ACCEPT_GITHUB)
        try {
            when (val code = conn.responseCode) {
                HttpURLConnection.HTTP_OK -> conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                HttpURLConnection.HTTP_NOT_FOUND -> null
                else -> throw IOException("HTTP $code")
            }
        } finally {
            conn.disconnect()
        }
    }

    /**
     * The newest Android release over [currentVersionName], found by its tag. The list of releases does not do: the cores' are in it
     * too, and GitHub puts one day's releases in order of name, so on a day with many the phone's was past the 30 asked for.
     * [get] gives the text of an address, null if there is none.
     */
    internal fun findUpdate(currentVersionName: String, get: (String) -> String?): CheckResult {
        val current = SemVer.parse(currentVersionName) ?: return CheckResult.Error("invalid version")
        val newer = TAG_RE.findAll(get(TAGS_URL) ?: return CheckResult.Error("HTTP 404"))
            .mapNotNull { m -> SemVer.parse(m.groupValues[1]) }.filter { it > current }.distinct().sortedDescending().take(MAX_TAGS).toList()
        for (v in newer) {                                          // a tag may be there before its release, or without an APK
            val release = get("$RELEASE_URL$TAG_PREFIX${v.raw}") ?: continue
            val r = parseReleases("[$release]", currentVersionName)
            if (r !is CheckResult.UpToDate) return r
        }
        return CheckResult.UpToDate
    }

    internal fun parseReleases(jsonText: String, currentVersionName: String): CheckResult {
        val currentVer = SemVer.parse(currentVersionName.removePrefix(TAG_PREFIX).removePrefix("v"))
            ?: return CheckResult.Error("invalid version")
        val arr = JSONArray(jsonText)

        var bestVer: SemVer? = null
        var bestRelease: JSONObject? = null
        var bestAsset: JSONObject? = null

        for (i in 0 until arr.length()) {
            val r = arr.optJSONObject(i) ?: continue
            if (r.optBoolean("draft", false)) continue
            val tag = optNonNullString(r, "tag_name")
            if (!tag.startsWith(TAG_PREFIX)) continue
            val ver = SemVer.parse(tag.removePrefix(TAG_PREFIX)) ?: continue
            if (ver <= currentVer) continue
            val apkAsset = findApkAsset(r.optJSONArray("assets")) ?: continue
            if (bestVer == null || ver > bestVer) {
                bestVer = ver
                bestRelease = r
                bestAsset = apkAsset
            }
        }

        val ver = bestVer ?: return CheckResult.UpToDate
        val rel = bestRelease ?: return CheckResult.UpToDate
        val asset = bestAsset ?: return CheckResult.UpToDate

        val tag = optNonNullString(rel, "tag_name")
        val releaseName = optNonNullString(rel, "name").trim().ifEmpty { tag }
        val apkName = optNonNullString(asset, "name")
        val downloadUrl = optNonNullString(asset, "browser_download_url")
        if (!downloadUrl.startsWith("https://")) {
            return CheckResult.Error("invalid download URL")
        }

        val expectedSha256 = extractExpectedSha256(asset, optNonNullString(rel, "body"), apkName)
            ?: return CheckResult.Unverified(ver.raw)

        val expectedSize = asset.optLong("size", -1L)
        return CheckResult.Available(
            ReleaseInfo(
                tag = tag,
                version = ver,
                name = releaseName,
                apkName = apkName,
                downloadUrl = downloadUrl,
                expectedSize = expectedSize,
                expectedSha256 = expectedSha256
            )
        )
    }

    private fun findApkAsset(assets: JSONArray?): JSONObject? {
        if (assets == null) return null
        for (i in 0 until assets.length()) {
            val a = assets.optJSONObject(i) ?: continue
            val name = optNonNullString(a, "name")
            if (name.endsWith(".apk")) return a
        }
        return null
    }

    private fun extractExpectedSha256(asset: JSONObject, body: String, apkName: String): String? {
        val rawDigest = optNonNullString(asset, "digest").trim()
        val fromDigest = DIGEST_RE.matchEntire(rawDigest)?.groupValues?.get(1)?.lowercase(Locale.US)
        if (fromDigest != null) return fromDigest

        for (rawLine in body.lineSequence()) {
            val m = BODY_SHA_RE.matchEntire(rawLine.trim()) ?: continue
            if (m.groupValues[2].trim() == apkName) {
                return m.groupValues[1].lowercase(Locale.US)
            }
        }
        return null
    }

    private fun optNonNullString(obj: JSONObject, key: String): String =
        if (obj.isNull(key)) "" else obj.optString(key, "")

    /**
     * Standard platform HttpsURLConnection only: default TLS verification, no custom TrustManager or
     * HostnameVerifier, 10 s connect / 20 s read timeouts, no token, no personal data.
     */
    private fun openHttps(urlStr: String, acceptHeader: String?): HttpsURLConnection {
        var current = URL(urlStr)
        for (hop in 0..MAX_REDIRECTS) {
            if (!current.protocol.equals("https", ignoreCase = true)) {
                throw IOException("HTTPS required")
            }
            val conn = (current.openConnection() as? HttpsURLConnection)
                ?: throw IOException("HTTPS connection required")
            conn.instanceFollowRedirects = false
            conn.connectTimeout = CONNECT_TIMEOUT_MS
            conn.readTimeout = READ_TIMEOUT_MS
            conn.requestMethod = "GET"
            conn.setRequestProperty("User-Agent", USER_AGENT)
            if (acceptHeader != null) {
                conn.setRequestProperty("Accept", acceptHeader)
            }
            val code = conn.responseCode
            if (code == HttpURLConnection.HTTP_MOVED_PERM ||
                code == HttpURLConnection.HTTP_MOVED_TEMP ||
                code == HttpURLConnection.HTTP_SEE_OTHER ||
                code == 307 || code == 308
            ) {
                val location = conn.getHeaderField("Location")
                conn.disconnect()
                if (location.isNullOrBlank()) throw IOException("HTTP $code without Location")
                current = URL(current, location)
                continue
            }
            return conn
        }
        throw IOException("Too many redirects")
    }

    private class CancelledException : Exception()
    private class RoomActiveException : Exception()

    fun startDownloadAndInstall(
        ctx: Context,
        release: ReleaseInfo,
        cancelFlag: AtomicBoolean,
        cb: DownloadCallback
    ) {
        val appCtx = ctx.applicationContext
        if (isRoomActive()) {
            main.post { cb.onError(DownloadError.RoomActive) }
            return
        }
        if (!appCtx.packageManager.canRequestPackageInstalls()) {
            main.post { cb.onError(DownloadError.PermissionRequired) }
            return
        }
        if (!installing.compareAndSet(false, true)) {
            main.post { cb.onError(DownloadError.Failed("update already in progress")) }
            return
        }

        Thread {
            var partFile: File? = null
            var apkFile: File? = null
            try {
                clearDownloads(appCtx)
                val dir = updatesDir(appCtx).apply { mkdirs() }
                val safeTag = release.tag.replace(SAFE_FILE_RE, "_")
                val part = File(dir, "update-$safeTag.apk.part")
                val apk = File(dir, "update-$safeTag.apk")
                partFile = part
                apkFile = apk

                main.post { cb.onProgress(Stage.DOWNLOADING, 0) }
                downloadFile(release, part, cancelFlag) { pct ->
                    main.post { cb.onProgress(Stage.DOWNLOADING, pct) }
                }

                if (cancelFlag.get()) throw CancelledException()
                if (isRoomActive()) throw RoomActiveException()

                if (!part.renameTo(apk)) {
                    throw IOException("could not finalize download")
                }

                main.post { cb.onProgress(Stage.VERIFYING, 100) }
                val actualSize = apk.length()
                if (actualSize <= 0L || (release.expectedSize > 0L && actualSize != release.expectedSize)) {
                    main.post { cb.onError(DownloadError.VerifyFailed) }
                    return@Thread
                }

                val actualSha = sha256File(apk)
                if (!MessageDigest.isEqual(
                        actualSha.toByteArray(Charsets.US_ASCII),
                        release.expectedSha256.lowercase(Locale.US).toByteArray(Charsets.US_ASCII)
                    )
                ) {
                    main.post { cb.onError(DownloadError.VerifyFailed) }
                    return@Thread
                }

                when (verifyApkSignature(appCtx, apk)) {
                    SigCheck.OK -> {}
                    SigCheck.INVALID_APK -> {
                        main.post { cb.onError(DownloadError.InvalidApk) }
                        return@Thread
                    }
                    SigCheck.DIFFERENT_SIGNER -> {
                        main.post { cb.onError(DownloadError.DifferentSigner) }
                        return@Thread
                    }
                }

                if (cancelFlag.get()) throw CancelledException()
                if (isRoomActive()) throw RoomActiveException()
                if (!appCtx.packageManager.canRequestPackageInstalls()) {
                    main.post { cb.onError(DownloadError.PermissionRequired) }
                    return@Thread
                }

                main.post { cb.onProgress(Stage.INSTALLING, 100) }
                commitPackageInstallerSession(appCtx, apk)
                main.post { cb.onCommitted() }
            } catch (_: CancelledException) {
                main.post { cb.onError(DownloadError.Cancelled) }
            } catch (_: RoomActiveException) {
                main.post { cb.onError(DownloadError.RoomActive) }
            } catch (_: VerifyMismatchException) {
                main.post { cb.onError(DownloadError.VerifyFailed) }
            } catch (e: Exception) {
                val detail = e.message?.takeIf { it.isNotBlank() } ?: e.javaClass.simpleName
                main.post { cb.onError(DownloadError.Failed(detail)) }
            } finally {
                // Once written and fsynced into the PackageInstaller session (or on any failure), delete local APKs.
                try { partFile?.delete() } catch (_: Exception) {}
                try { apkFile?.delete() } catch (_: Exception) {}
                clearDownloads(appCtx)
                installing.set(false)
            }
        }.start()
    }

    private class VerifyMismatchException : Exception()

    private fun downloadFile(
        release: ReleaseInfo,
        dest: File,
        cancelFlag: AtomicBoolean,
        onPercent: (Int) -> Unit
    ) {
        val conn = openHttps(release.downloadUrl, null)
        try {
            val code = conn.responseCode
            if (code != HttpURLConnection.HTTP_OK) {
                throw IOException("HTTP $code")
            }
            val contentLength = conn.contentLengthLong
            if (release.expectedSize > 0L && contentLength > 0L && contentLength != release.expectedSize) {
                throw VerifyMismatchException()
            }
            val expectedTotal = if (release.expectedSize > 0L) release.expectedSize else contentLength
            if (expectedTotal > MAX_APK_BYTES) {
                throw IOException("APK too large")
            }

            conn.inputStream.use { inp ->
                dest.outputStream().use { out ->
                    val buf = ByteArray(32768)
                    var downloaded = 0L
                    var lastPct = -1
                    while (true) {
                        if (cancelFlag.get()) throw CancelledException()
                        if (isRoomActive()) throw RoomActiveException()
                        val n = inp.read(buf)
                        if (n < 0) break
                        downloaded += n
                        if (downloaded > MAX_APK_BYTES) {
                            throw IOException("APK too large")
                        }
                        out.write(buf, 0, n)
                        if (expectedTotal > 0L) {
                            val pct = ((downloaded * 100L) / expectedTotal).toInt().coerceIn(0, 100)
                            if (pct != lastPct) {
                                lastPct = pct
                                onPercent(pct)
                            }
                        }
                    }
                    out.flush()
                    if (contentLength > 0L && downloaded != contentLength) {
                        throw VerifyMismatchException()
                    }
                }
            }
        } finally {
            conn.disconnect()
        }
    }

    private enum class SigCheck { OK, INVALID_APK, DIFFERENT_SIGNER }

    private fun verifyApkSignature(ctx: Context, apkFile: File): SigCheck {
        val pm = ctx.packageManager
        val installedInfo = getInstalledPackageInfo(pm, ctx.packageName) ?: return SigCheck.DIFFERENT_SIGNER
        val archiveInfo = getArchivePackageInfo(pm, apkFile.absolutePath) ?: return SigCheck.INVALID_APK
        if (archiveInfo.packageName != ctx.packageName) return SigCheck.INVALID_APK
        return if (sameSigningCert(installedInfo.signingInfo, archiveInfo.signingInfo)) {
            SigCheck.OK
        } else {
            SigCheck.DIFFERENT_SIGNER
        }
    }

    private fun getInstalledPackageInfo(pm: PackageManager, pkg: String): PackageInfo? = try {
        if (Build.VERSION.SDK_INT >= 33) {
            pm.getPackageInfo(
                pkg,
                PackageManager.PackageInfoFlags.of(PackageManager.GET_SIGNING_CERTIFICATES.toLong())
            )
        } else {
            @Suppress("DEPRECATION")
            pm.getPackageInfo(pkg, PackageManager.GET_SIGNING_CERTIFICATES)
        }
    } catch (_: Exception) {
        null
    }

    private fun getArchivePackageInfo(pm: PackageManager, path: String): PackageInfo? = try {
        if (Build.VERSION.SDK_INT >= 33) {
            pm.getPackageArchiveInfo(
                path,
                PackageManager.PackageInfoFlags.of(PackageManager.GET_SIGNING_CERTIFICATES.toLong())
            )
        } else {
            @Suppress("DEPRECATION")
            pm.getPackageArchiveInfo(path, PackageManager.GET_SIGNING_CERTIFICATES)
        }
    } catch (_: Exception) {
        null
    }

    private fun sameSigningCert(installed: SigningInfo?, archive: SigningInfo?): Boolean {
        if (installed == null || archive == null) return false
        val instSigs = extractSignerDigests(installed) ?: return false
        val archSigs = extractSignerDigests(archive) ?: return false
        if (installed.hasMultipleSigners() || archive.hasMultipleSigners()) {
            return instSigs == archSigs
        }
        if (instSigs == archSigs) return true
        return archive.hasPastSigningCertificates() && instSigs.all { it in archSigs }
    }

    private fun extractSignerDigests(info: SigningInfo): Set<String>? {
        val sigs = if (info.hasMultipleSigners()) {
            info.apkContentsSigners
        } else {
            info.signingCertificateHistory?.takeIf { it.isNotEmpty() } ?: info.apkContentsSigners
        }
        if (sigs.isNullOrEmpty()) return null
        return sigs.map { sha256Bytes(it.toByteArray()) }.toSet()
    }

    private fun commitPackageInstallerSession(ctx: Context, apkFile: File) {
        val installer = ctx.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
            setAppPackageName(ctx.packageName)
            setSize(apkFile.length())
            if (Build.VERSION.SDK_INT >= 31) {
                setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_REQUIRED)
            }
        }
        var sessionId = -1
        var session: PackageInstaller.Session? = null
        var committed = false
        try {
            sessionId = installer.createSession(params)
            session = installer.openSession(sessionId)
            apkFile.inputStream().use { inp ->
                session.openWrite("base.apk", 0L, apkFile.length()).use { out ->
                    inp.copyTo(out)
                    session.fsync(out)
                }
            }
            val callbackIntent = Intent(ctx, UpdateInstallReceiver::class.java).apply {
                action = UpdateInstallReceiver.ACTION_INSTALL_RESULT
            }
            val piFlags = PendingIntent.FLAG_UPDATE_CURRENT or
                if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0
            val pi = PendingIntent.getBroadcast(ctx, sessionId, callbackIntent, piFlags)
            session.commit(pi.intentSender)
            committed = true
        } finally {
            try { session?.close() } catch (_: Exception) {}
            if (!committed && sessionId != -1) {
                try { installer.abandonSession(sessionId) } catch (_: Exception) {}
            }
        }
    }

    internal fun onInstallUserActionStarted() {
        main.post { installListener?.onInstallUserActionStarted() }
    }

    internal fun onInstallFinished(success: Boolean, cancelled: Boolean, detail: String?) {
        if (success) availableRelease = null
        val result = InstallResult(success, cancelled, detail)
        main.post {
            val l = installListener
            if (l != null) {
                l.onInstallFinished(result)
            } else {
                pendingInstallResult = result
            }
        }
    }

    private fun sha256File(file: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { inp ->
            val buf = ByteArray(65536)
            while (true) {
                val k = inp.read(buf)
                if (k < 0) break
                md.update(buf, 0, k)
            }
        }
        return toHex(md.digest())
    }

    private fun sha256Bytes(bytes: ByteArray): String =
        toHex(MessageDigest.getInstance("SHA-256").digest(bytes))

    private fun toHex(bytes: ByteArray): String =
        bytes.joinToString("") { "%02x".format(Locale.US, it) }
}

/** Receives PackageInstaller session status broadcasts (registered in AndroidManifest with exported=false). */
class UpdateInstallReceiver : BroadcastReceiver() {
    companion object {
        const val ACTION_INSTALL_RESULT = "io.pixeltether.room.ACTION_INSTALL_RESULT"
    }

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != ACTION_INSTALL_RESULT) return
        val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)
        val detail = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE)
        when (status) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                val confirm = if (Build.VERSION.SDK_INT >= 33) {
                    intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)
                } else {
                    @Suppress("DEPRECATION")
                    intent.getParcelableExtra(Intent.EXTRA_INTENT)
                }
                if (confirm != null) {
                    confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    try {
                        context.startActivity(confirm)
                        Updater.onInstallUserActionStarted()
                    } catch (e: Exception) {
                        Updater.clearDownloads(context)
                        Updater.onInstallFinished(
                            success = false,
                            cancelled = false,
                            detail = e.message?.takeIf { it.isNotBlank() } ?: e.javaClass.simpleName
                        )
                    }
                } else {
                    Updater.clearDownloads(context)
                    Updater.onInstallFinished(
                        success = false,
                        cancelled = false,
                        detail = "missing confirmation intent"
                    )
                }
            }
            PackageInstaller.STATUS_SUCCESS -> {
                Updater.clearDownloads(context)
                Updater.onInstallFinished(success = true, cancelled = false, detail = null)
            }
            PackageInstaller.STATUS_FAILURE_ABORTED -> {
                Updater.clearDownloads(context)
                Updater.onInstallFinished(success = false, cancelled = true, detail = detail)
            }
            else -> {
                Updater.clearDownloads(context)
                val reason = detail?.takeIf { it.isNotBlank() } ?: statusLabel(status)
                Updater.onInstallFinished(success = false, cancelled = false, detail = reason)
            }
        }
    }

    private fun statusLabel(status: Int): String = when (status) {
        PackageInstaller.STATUS_FAILURE_BLOCKED -> "blocked"
        PackageInstaller.STATUS_FAILURE_CONFLICT -> "conflict"
        PackageInstaller.STATUS_FAILURE_INCOMPATIBLE -> "incompatible"
        PackageInstaller.STATUS_FAILURE_INVALID -> "invalid"
        PackageInstaller.STATUS_FAILURE_STORAGE -> "storage"
        else -> "status $status"
    }
}
