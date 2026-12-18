package io.pixeltether.room

import android.content.Context
import android.system.Os
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean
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
    /** where scripts/package_core.sh puts Android builds inside a core zip: <single top folder>/android-arm64/<file> */
    private const val TWIN_DIR = "android-arm64"
    private const val TWIN_FILE = "gpsp_libretro.so"
    const val NEO_LINK_FILE = "neogeo_pixeltether_libretro.so"
    const val NEO_STOCK_FILE = "fbneo_libretro.so"
    private const val NEO_TAG_PREFIX = "neogeo-v"
    private const val MAX_ZIP = 64L * 1024 * 1024
    private const val MAX_NEO_ZIP = 150L * 1024 * 1024
    private const val MAX_NEO_ENTRY = 256L * 1024 * 1024
    private const val MAX_REDIRECTS = 5
    private const val MAX_PAGES = 5
    private const val DL_PREFIX = "https://github.com/$REPO/releases/download/"
    private val SHA_RE = Regex("[0-9a-f]{64}")
    private val PT_TRUST_RE = Regex("```pt-trust\\s*\\r?\\n(.*?)```", RegexOption.DOT_MATCHES_ALL)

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

    /** Outcome of [downloadNeoGeo]: ok = installed and verified, cancelled = user cancelled, text = message for the user. */
    class NeoGeoResult(val ok: Boolean, val text: String, val cancelled: Boolean = false)

    private class CancelledException : Exception()

    private fun optStr(o: JSONObject, k: String): String = if (o.isNull(k)) "" else o.optString(k, "")

    /** HTTPS-only GET with manual redirect hops (default platform TLS trust store; never follows HTTP redirects). */
    private fun openHttps(urlStr: String, accept: String?, readTimeoutMs: Int = 20_000): HttpsURLConnection {
        var current = URL(urlStr)
        for (hop in 0..MAX_REDIRECTS) {
            if (!current.protocol.equals("https", ignoreCase = true)) throw IOException("HTTPS required")
            val conn = (current.openConnection() as? HttpsURLConnection) ?: throw IOException("HTTPS required")
            conn.instanceFollowRedirects = false
            conn.connectTimeout = 10_000
            conn.readTimeout = readTimeoutMs
            conn.requestMethod = "GET"
            conn.setRequestProperty("User-Agent", "PixelTether-Room")
            if (accept != null) conn.setRequestProperty("Accept", accept)
            val code = conn.responseCode
            if (code == HttpURLConnection.HTTP_MOVED_PERM || code == HttpURLConnection.HTTP_MOVED_TEMP ||
                code == HttpURLConnection.HTTP_SEE_OTHER || code == 307 || code == 308) {
                val loc = conn.getHeaderField("Location")
                conn.disconnect()
                if (loc.isNullOrBlank()) throw IOException("HTTP $code without Location")
                current = URL(current, loc)
                continue
            }
            return conn
        }
        throw IOException("Too many redirects")
    }

    /**
     * Downloads the latest official Neo Geo core release zip from [REPO], verifies GitHub's asset digest and exact size
     * (limit 150 MiB), extracts ONLY <top>/android-arm64/neogeo_pixeltether_libretro.so and
     * <top>/android-arm64/fbneo_libretro.so (names compared, never used as paths), verifies both against the release's
     * pt-trust lines (sha256 + size, arm64-v8a), and stores them together in [Cores.neoGeoDir].
     * Runs on a background thread; [progress] gets (message, percent 0..100 or -1). Never throws.
     */
    fun downloadNeoGeo(
        ctx: Context,
        cancel: AtomicBoolean = AtomicBoolean(false),
        progress: (String, Int) -> Unit = { _, _ -> }
    ): NeoGeoResult = try {
        downloadNeoGeoInner(ctx, cancel, progress)
    } catch (_: CancelledException) {
        NeoGeoResult(false, ctx.getString(R.string.play_neo_cancelled), cancelled = true)
    } catch (e: Throwable) {
        NeoGeoResult(false, ctx.getString(R.string.play_neo_failed, why(e, ctx)))
    }

    private fun downloadNeoGeoInner(
        ctx: Context,
        cancel: AtomicBoolean,
        progress: (String, Int) -> Unit
    ): NeoGeoResult {
        progress(ctx.getString(R.string.play_neo_checking), -1)
        var bestVer: Updater.SemVer? = null
        var bestRel: JSONObject? = null
        var bestTag = ""
        for (page in 1..MAX_PAGES) {
            if (cancel.get()) throw CancelledException()
            val apiUrl = if (page == 1) "https://api.github.com/repos/$REPO/releases?per_page=100"
                         else "https://api.github.com/repos/$REPO/releases?per_page=100&page=$page"
            val conn = openHttps(apiUrl, "application/vnd.github+json")
            val bodyText = try {
                val code = conn.responseCode
                if (code == 403 || code == 429)
                    return NeoGeoResult(false, ctx.getString(R.string.play_neo_failed, ctx.getString(R.string.cores_err_limit, code)))
                if (code != 200)
                    return NeoGeoResult(false, ctx.getString(R.string.play_neo_failed, "HTTP $code"))
                conn.inputStream.bufferedReader().readText()
            } finally { conn.disconnect() }
            val arr = JSONArray(bodyText)
            for (i in 0 until arr.length()) {
                val r = arr.optJSONObject(i) ?: continue
                if (r.optBoolean("draft", false)) continue
                val tag = optStr(r, "tag_name").trim()
                if (!tag.startsWith(NEO_TAG_PREFIX)) continue
                val ver = Updater.SemVer.parse(tag.removePrefix(NEO_TAG_PREFIX)) ?: continue
                // only releases that carry the Android files (pt-trust block with both arm64 entries): neogeo-v1.3.0
                // shipped without them, and the newest release must not hide an older one the phone can install
                val blk = PT_TRUST_RE.find(optStr(r, "body"))?.groupValues?.get(1) ?: continue
                if (parse(blk).count { it.abi == ABI && it.size in 1..MAX_NEO_ENTRY } < 2) continue
                if (bestVer == null || ver > bestVer) {
                    bestVer = ver; bestRel = r; bestTag = tag
                }
            }
            if (arr.length() < 100) break
        }
        val rel = bestRel ?: return NeoGeoResult(false, ctx.getString(R.string.play_neo_no_release))
        if (cancel.get()) throw CancelledException()

        val block = PT_TRUST_RE.find(optStr(rel, "body"))?.groupValues?.get(1)
        val want = if (block != null) parse(block).filter { it.abi == ABI && it.size in 1..MAX_NEO_ENTRY } else emptyList()
        if (want.size < 2) return NeoGeoResult(false, ctx.getString(R.string.play_neo_no_android, bestTag))

        val expectedName = "PixelTether-$bestTag-core.zip"
        var asset: JSONObject? = null
        val assets = rel.optJSONArray("assets")
        if (assets != null) {
            for (a in 0 until assets.length()) {
                val o = assets.optJSONObject(a) ?: continue
                if (optStr(o, "name") == expectedName) { asset = o; break }
            }
        }
        if (asset == null) return NeoGeoResult(false, ctx.getString(R.string.play_neo_no_asset, bestTag))
        val url = optStr(asset, "browser_download_url")
        if (!url.startsWith("$DL_PREFIX$bestTag/"))
            return NeoGeoResult(false, ctx.getString(R.string.play_neo_unverified, bestTag))
        val zipSize = asset.optLong("size", -1L)
        if (zipSize !in 1..MAX_NEO_ZIP)
            return NeoGeoResult(false, ctx.getString(R.string.play_neo_unverified, bestTag))
        val rawDigest = optStr(asset, "digest").trim()
        if (!rawDigest.startsWith("sha256:"))
            return NeoGeoResult(false, ctx.getString(R.string.play_neo_unverified, bestTag))
        val zipSha = rawDigest.removePrefix("sha256:").lowercase(Locale.US)
        if (!zipSha.matches(SHA_RE))
            return NeoGeoResult(false, ctx.getString(R.string.play_neo_unverified, bestTag))

        val dir = Cores.neoGeoDir(ctx).apply { mkdirs() }
        val tmpZip = File(dir, "download.zip.part")
        val linkPart = File(dir, "$NEO_LINK_FILE.part")
        val stockPart = File(dir, "$NEO_STOCK_FILE.part")
        val metaPart = File(dir, "${Cores.NEO_MANIFEST}.part")
        try {
            progress(ctx.getString(R.string.play_neo_downloading, bestTag, 0), 0)
            val conn = openHttps(url, null, 30_000)
            val gotZipSha: String
            var done = 0L
            try {
                val code = conn.responseCode
                if (code != 200 || !conn.url.protocol.equals("https", ignoreCase = true))
                    return NeoGeoResult(false, ctx.getString(R.string.play_neo_failed, "HTTP $code"))
                val md = MessageDigest.getInstance("SHA-256")
                val buf = ByteArray(65536)
                var lastPct = 0
                conn.inputStream.use { inp ->
                    tmpZip.outputStream().buffered(65536).use { out ->
                        while (true) {
                            if (cancel.get()) throw CancelledException()
                            val k = inp.read(buf)
                            if (k < 0) break
                            done += k
                            if (done > zipSize) return NeoGeoResult(false, ctx.getString(R.string.play_neo_bad_zip))
                            md.update(buf, 0, k)
                            out.write(buf, 0, k)
                            val pct = ((done * 100L) / zipSize).toInt().coerceIn(0, 100)
                            if (pct != lastPct) {
                                lastPct = pct
                                progress(ctx.getString(R.string.play_neo_downloading, bestTag, pct), pct)
                            }
                        }
                    }
                }
                gotZipSha = md.digest().joinToString("") { "%02x".format(it) }
            } finally { conn.disconnect() }

            if (done != zipSize || tmpZip.length() != zipSize ||
                !MessageDigest.isEqual(gotZipSha.toByteArray(Charsets.US_ASCII), zipSha.toByteArray(Charsets.US_ASCII))) {
                return NeoGeoResult(false, ctx.getString(R.string.play_neo_bad_zip))
            }

            progress(ctx.getString(R.string.play_neo_verifying), -1)
            val verified = extractVerifiedNeoGeo(tmpZip, want, linkPart, stockPart, cancel)
            tmpZip.delete()
            if (verified == null) return NeoGeoResult(false, ctx.getString(R.string.play_neo_bad_cores))
            val (linkEntry, stockEntry) = verified

            setCorePerms(linkPart)
            setCorePerms(stockPart)
            metaPart.writeText(
                "# neogeo core from official release $bestTag\n" +
                "${linkEntry.sha256} ${linkEntry.size} $NEO_LINK_FILE\n" +
                "${stockEntry.sha256} ${stockEntry.size} $NEO_STOCK_FILE\n"
            )
            val linkDst = File(dir, NEO_LINK_FILE)
            val stockDst = File(dir, NEO_STOCK_FILE)
            val metaDst = File(dir, Cores.NEO_MANIFEST)
            metaDst.delete()
            if (!linkPart.renameTo(linkDst))
                return NeoGeoResult(false, ctx.getString(R.string.play_neo_failed, "store $NEO_LINK_FILE"))
            if (!stockPart.renameTo(stockDst)) {
                linkDst.delete()
                return NeoGeoResult(false, ctx.getString(R.string.play_neo_failed, "store $NEO_STOCK_FILE"))
            }
            if (!metaPart.renameTo(metaDst)) {
                linkDst.delete(); stockDst.delete()
                return NeoGeoResult(false, ctx.getString(R.string.play_neo_failed, "store manifest"))
            }
            Cores.invalidateNeoGeoCache()
            return NeoGeoResult(true, ctx.getString(R.string.play_neo_installed, bestTag))
        } finally {
            tmpZip.delete()
            linkPart.delete()
            stockPart.delete()
            metaPart.delete()
        }
    }

    private fun setCorePerms(f: File) {
        try {
            Os.chmod(f.absolutePath, 0x1c0)
        } catch (_: Exception) {
            f.setReadable(true, true); f.setWritable(true, true); f.setExecutable(true, true)
        }
    }

    /**
     * Streams ONLY <top>/android-arm64/neogeo_pixeltether_libretro.so and <top>/android-arm64/fbneo_libretro.so out of
     * [zipFile] into hardcoded destination files [linkPart] and [stockPart] (zip entry names are compared strictly and
     * never used as filesystem paths). Verifies ELF header, exact byte size and SHA-256 against [want].
     */
    private fun extractVerifiedNeoGeo(
        zipFile: File,
        want: List<Entry>,
        linkPart: File,
        stockPart: File,
        cancel: AtomicBoolean
    ): Pair<Entry, Entry>? {
        val maxEntrySize = minOf(want.maxOf { it.size }, MAX_NEO_ENTRY)
        var topDir: String? = null
        var linkEntry: Entry? = null
        var stockEntry: Entry? = null
        ZipInputStream(zipFile.inputStream().buffered(65536)).use { z ->
            val buf = ByteArray(65536)
            while (true) {
                if (cancel.get()) throw CancelledException()
                val e = z.nextEntry ?: break
                if (e.isDirectory) continue
                val parts = e.name.split("/")
                if (parts.size != 3 || parts[0].isEmpty() || parts[0] == "." || parts[0] == ".." ||
                    parts[1] != TWIN_DIR) continue
                val isLink = parts[2] == NEO_LINK_FILE
                val isStock = parts[2] == NEO_STOCK_FILE
                if (!isLink && !isStock) continue
                if (topDir == null) topDir = parts[0] else if (topDir != parts[0]) return null
                if ((isLink && linkEntry != null) || (isStock && stockEntry != null)) return null
                val dst = if (isLink) linkPart else stockPart
                val md = MessageDigest.getInstance("SHA-256")
                val magic = ByteArray(4)
                var magicLen = 0
                var total = 0L
                dst.outputStream().buffered(65536).use { out ->
                    while (true) {
                        if (cancel.get()) throw CancelledException()
                        val k = z.read(buf)
                        if (k < 0) break
                        if (magicLen < 4) {
                            val take = minOf(4 - magicLen, k)
                            System.arraycopy(buf, 0, magic, magicLen, take)
                            magicLen += take
                        }
                        total += k
                        if (total > maxEntrySize) return null
                        md.update(buf, 0, k)
                        out.write(buf, 0, k)
                    }
                }
                if (magicLen < 4 || magic[0] != 0x7f.toByte() || magic[1] != 'E'.code.toByte() ||
                    magic[2] != 'L'.code.toByte() || magic[3] != 'F'.code.toByte()) return null
                val sha = md.digest().joinToString("") { "%02x".format(it) }
                val entry = want.firstOrNull { it.sha256 == sha && it.size == total } ?: return null
                if (isLink) linkEntry = entry else stockEntry = entry
            }
        }
        val le = linkEntry ?: return null
        val se = stockEntry ?: return null
        return if (le.sha256 != se.sha256) le to se else null
    }
}
