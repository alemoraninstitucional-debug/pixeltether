package io.pixeltether.room

import android.content.Context
import org.json.JSONArray
import java.io.File
import java.io.InputStream
import java.net.URL
import java.security.MessageDigest
import java.util.zip.ZipInputStream
import javax.net.ssl.HttpsURLConnection

/**
 * Which core libraries this phone may load. Native code is loaded ONLY when its SHA-256 is listed here.
 * Sources:
 *  1. assets/trusted_cores.txt, bundled in the APK at build time (the cores built from this release's source);
 *  2. the official core releases (tags gpsp-v*), read over TLS from the GitHub API: the "pt-trust" block of the
 *     release notes, written by the release script. As with the console updater there is no code signature:
 *     trust rests on TLS to api.github.com, the release notes and GitHub's asset digest. Honest limit: whoever
 *     controls the release repository controls this list.
 * Line format (pth_trust_parse): "sha256hex size link_abi abi build id..."
 */
object TrustList {
    const val REPO = "alemoraninstitucional-debug/pixeltether"
    const val ABI = "arm64-v8a"
    const val MAX_ROM = 32L * 1024 * 1024
    /** where scripts/package_core.sh puts the twin inside a gpsp core zip: <single top folder>/android-arm64/gpsp_libretro.so */
    private const val TWIN_DIR = "android-arm64"
    private const val TWIN_FILE = "gpsp_libretro.so"
    private const val MAX_ZIP = 64L * 1024 * 1024
    private const val DL_PREFIX = "https://github.com/$REPO/releases/download/"

    data class Entry(val sha256: String, val size: Long, val linkAbi: Int, val abi: String, val buildId: String)

    fun parse(text: String): List<Entry> = text.lineSequence().map { it.trim() }
        .filter { it.isNotEmpty() && !it.startsWith("#") }.mapNotNull { l ->
            val p = l.split(Regex("\\s+"), limit = 5)
            if (p.size < 5 || !p[0].matches(Regex("[0-9a-f]{64}"))) null
            else Entry(p[0], p[1].toLongOrNull() ?: return@mapNotNull null, p[2].toIntOrNull() ?: return@mapNotNull null,
                p[3], p[4])
        }.toList()

    fun bundledText(ctx: Context): String = ctx.assets.open("trusted_cores.txt").bufferedReader().readText()
    /** every build id bundled in this APK (one per line of assets/bundled_core.txt); the first is the current build */
    fun bundledBuildIds(ctx: Context): List<String> =
        ctx.assets.open("bundled_core.txt").bufferedReader().readLines().map { it.trim() }.filter { it.isNotEmpty() }
    /** the build of this app's own local player */
    fun bundledBuildId(ctx: Context): String = bundledBuildIds(ctx).first()
    private fun remoteFile(ctx: Context) = File(ctx.filesDir, "trusted_remote.txt")
    private fun twinFile(roomDir: File, sha: String) = File(File(roomDir, "cores"), "$sha.so")

    /** Official twins downloaded by [refresh]: (build id, absolute path) for every listed arm64 build whose file is in
     *  <roomDir>/cores/<sha256>.so with the listed size. The native host re-checks the SHA-256 against the trusted list
     *  before it loads anything, so a swapped file is refused there. Builds already bundled in the APK are not repeated. */
    fun downloadedTwins(ctx: Context, roomDir: File): List<Pair<String, String>> {
        val r = remoteFile(ctx)
        if (!r.exists()) return emptyList()
        val bundled = bundledBuildIds(ctx).toSet()
        return parse(r.readText()).filter { it.abi == ABI && it.buildId !in bundled }.distinctBy { it.buildId }
            .mapNotNull { e -> twinFile(roomDir, e.sha256).takeIf { it.isFile && it.length() == e.size }
                ?.let { e.buildId to it.absolutePath } }
    }

    /** bundled + last fetched official list, as text for the native server */
    fun current(ctx: Context): String {
        val r = remoteFile(ctx)
        return bundledText(ctx) + "\n" + (if (r.exists()) r.readText() else "")
    }

    private fun get(url: String): HttpsURLConnection {
        val c = URL(url).openConnection() as HttpsURLConnection   // platform TLS, default trust store, no overrides
        c.connectTimeout = 10_000; c.readTimeout = 20_000
        c.setRequestProperty("Accept", "application/vnd.github+json")
        c.setRequestProperty("User-Agent", "PixelTether-Room")
        return c
    }

    /** Outcome of [refresh]: always has a text the user can read (what was found, what was downloaded, or the error). */
    class RefreshResult(val ok: Boolean, val text: String)

    private fun why(e: Throwable, c: Context): String = when (e) {
        is java.net.UnknownHostException, is java.net.ConnectException, is java.net.NoRouteToHostException ->
            c.getString(R.string.cores_err_net)
        is java.net.SocketTimeoutException -> c.getString(R.string.cores_err_timeout)
        is javax.net.ssl.SSLException -> c.getString(R.string.cores_err_tls, e.message ?: "")
        else -> e.javaClass.simpleName + (e.message?.let { ": $it" } ?: "")
    }

    /** Fetch the pt-trust blocks of the official core releases; downloads the Android twins this phone lacks.
     *  Runs on a background thread; [progress] gets (message, percent or -1) and is called from that thread.
     *  Never throws: the result always says what happened. */
    fun refresh(ctx: Context, cacheDir: File, progress: (String, Int) -> Unit = { _, _ -> }): RefreshResult = try {
        refreshInner(ctx, cacheDir, progress)
    } catch (e: Throwable) {
        RefreshResult(false, ctx.getString(R.string.cores_failed, why(e, ctx)))
    }

    private fun refreshInner(ctx: Context, cacheDir: File, progress: (String, Int) -> Unit): RefreshResult {
        progress(ctx.getString(R.string.cores_checking), -1)
        val c = get("https://api.github.com/repos/$REPO/releases?per_page=100")
        val code = c.responseCode
        if (code == 403 || code == 429)
            return RefreshResult(false, ctx.getString(R.string.cores_failed, ctx.getString(R.string.cores_err_limit, code)))
        if (code != 200) return RefreshResult(false, ctx.getString(R.string.cores_failed, "HTTP $code"))
        val rel = JSONArray(c.inputStream.bufferedReader().readText())
        val have = bundledBuildIds(ctx).toMutableSet()
        remoteFile(ctx).takeIf { it.exists() }?.let { f -> parse(f.readText()).forEach { have += it.buildId } }
        val lines = StringBuilder("# official releases (TLS, api.github.com)\n")
        val cores = File(cacheDir, "cores").apply { mkdirs() }
        val versions = ArrayList<String>()
        val fresh = ArrayList<String>()
        var got = 0; var fetched = 0; var rejected = 0
        for (i in 0 until rel.length()) {
            val r = rel.getJSONObject(i)
            val tag = r.optString("tag_name")
            if (!tag.startsWith("gpsp-v")) continue
            versions += tag.removePrefix("gpsp-v")
            progress(ctx.getString(R.string.cores_release, tag), (i * 100) / rel.length())
            val body = r.optString("body")
            val block = Regex("```pt-trust\\s*\\n(.*?)```", RegexOption.DOT_MATCHES_ALL).find(body)?.groupValues?.get(1)
                ?: continue
            val entries = parse(block)
            entries.forEach { lines.append("${it.sha256} ${it.size} ${it.linkAbi} ${it.abi} ${it.buildId}\n") }
            got += entries.size
            entries.filter { it.abi == ABI && it.buildId !in have }.forEach { fresh += it.buildId }
            val want = entries.filter { it.abi == ABI }
            if (want.isEmpty() || want.all { twinFile(cacheDir, it.sha256).let { f -> f.isFile && f.length() == it.size } }) continue
            if (want.all { it.buildId in bundledBuildIds(ctx) }) continue
            val assets = r.getJSONArray("assets")
            for (a in 0 until assets.length()) {
                val asset = assets.getJSONObject(a)
                // official asset of this very release only: PixelTether-<tag>-core.zip from github.com/<REPO>/releases/download/
                if (asset.optString("name") != "PixelTether-$tag-core.zip") continue
                val url = asset.optString("browser_download_url")
                if (!url.startsWith("$DL_PREFIX$tag/")) continue
                val size = asset.optLong("size", -1)
                if (size !in 1..MAX_ZIP) continue
                val digest = asset.optString("digest").removePrefix("sha256:")
                if (!digest.matches(Regex("[0-9a-f]{64}"))) continue      // no GitHub digest: do not download
                val n = try {
                    fetchTwin(url, size, digest, want, cores) { pct -> progress(ctx.getString(R.string.cores_downloading, tag), pct) }
                } catch (e: java.io.IOException) { -1 }
                if (n < 0) rejected++ else fetched += n
            }
        }
        if (got > 0) remoteFile(ctx).writeText(lines.toString())
        val bundled = bundledBuildIds(ctx).joinToString(", ") { it.substringAfterLast(':') }
        val text = if (got == 0) {
            ctx.getString(R.string.cores_none, versions.size, versions.joinToString(", ").ifEmpty { "-" }, bundled)
        } else {
            ctx.getString(R.string.cores_found, got, fetched, fresh.distinct().size, bundled)
        } + (if (rejected > 0) " " + ctx.getString(R.string.cores_rejected, rejected) else "")
        return RefreshResult(true, text)
    }

    /** Downloads one core zip (HTTPS only, exact size and the GitHub asset sha256 checked) and extracts ONLY the member
     *  <top>/android-arm64/gpsp_libretro.so: the entry name is compared, never used as a path; the output name is the
     *  verified sha256. The twin must match a pt-trust line (sha256 and size). Returns the number stored, -1 if the
     *  download did not verify. */
    private fun fetchTwin(url: String, zipSize: Long, zipSha: String, want: List<Entry>, cores: File,
                          progress: (Int) -> Unit): Int {
        val tmp = File(cores, "download.zip.part")
        try {
            val conn = get(url)
            if (conn.responseCode != 200 || conn.url.protocol != "https") return -1
            conn.inputStream.use { inp -> tmp.outputStream().use { out ->
                val buf = ByteArray(65536); var done = 0L
                while (true) {
                    val k = inp.read(buf); if (k < 0) break
                    done += k
                    if (done > zipSize) return -1
                    out.write(buf, 0, k)
                    progress((done * 100 / zipSize).toInt())
                }
            } }
            if (tmp.length() != zipSize || sha256(tmp.inputStream()) != zipSha) return -1
            val limit = want.maxOf { it.size }
            var n = 0
            ZipInputStream(tmp.inputStream()).use { z ->
                while (true) {
                    val e = z.nextEntry ?: break
                    val parts = e.name.split("/")
                    if (e.isDirectory || parts.size != 3 || parts[0].isEmpty() || parts[1] != TWIN_DIR || parts[2] != TWIN_FILE) continue
                    val bos = java.io.ByteArrayOutputStream()
                    val b = ByteArray(65536); var total = 0L
                    while (true) {
                        val k = z.read(b); if (k < 0) break
                        total += k; if (total > limit) break
                        bos.write(b, 0, k)
                    }
                    if (total > limit) continue
                    val bytes = bos.toByteArray()
                    val sha = sha256(bytes.inputStream())
                    val entry = want.firstOrNull { it.sha256 == sha && it.size == bytes.size.toLong() } ?: continue
                    val out = File(cores, "${entry.sha256}.so")
                    val part = File(cores, "${entry.sha256}.so.part")
                    part.writeBytes(bytes)
                    if (!part.renameTo(out)) { part.delete(); continue }
                    n++
                }
            }
            return if (n > 0) n else -1
        } finally { tmp.delete() }
    }

    fun sha256(inp: InputStream): String {
        val md = MessageDigest.getInstance("SHA-256")
        inp.use { s -> val b = ByteArray(65536); while (true) { val k = s.read(b); if (k < 0) break; md.update(b, 0, k) } }
        return md.digest().joinToString("") { "%02x".format(it) }
    }
}
