package io.pixeltether.room

import android.content.Context
import android.net.Uri
import android.provider.DocumentsContract

/**
 * The user's PixelTether folder (chosen once with the system folder picker, a persisted read + write grant on that
 * folder only). Battery saves live in <folder>/saves/<ROM name>.srm, the same name RetroArch gives them next to the
 * ROM on the consoles, so a save can be copied between the phone and a console. <folder>/roms/ is only created as
 * a place for the user's ROMs: the app reads a ROM the user picks and never moves or changes it.
 * Every call is best effort: without a folder, or when the grant was revoked, it returns null/false and the caller
 * keeps the app-private copy.
 */
object SaveFolder {
    const val SAVES = "saves"
    const val ROMS = "roms"
    private const val DIR = DocumentsContract.Document.MIME_TYPE_DIR

    /** "<ROM name without extension>.srm", with only the characters file systems refuse replaced */
    fun saveName(romName: String): String {
        val base = romName.substringBeforeLast('.').ifEmpty { romName }.ifEmpty { "game" }
        return base.replace(Regex("[/\\\\:*?\"<>|\\x00-\\x1f]"), "_").take(120) + ".srm"
    }

    private fun rootDoc(tree: Uri): Uri =
        DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))

    private fun child(c: Context, tree: Uri, parent: Uri, name: String): Uri? {
        val kids = DocumentsContract.buildChildDocumentsUriUsingTree(tree, DocumentsContract.getDocumentId(parent))
        c.contentResolver.query(kids, arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID,
            DocumentsContract.Document.COLUMN_DISPLAY_NAME), null, null, null)?.use {
            while (it.moveToNext()) if (it.getString(1) == name) return DocumentsContract.buildDocumentUriUsingTree(tree, it.getString(0))
        }
        return null
    }

    private fun dir(c: Context, tree: Uri, name: String, create: Boolean): Uri? {
        val root = rootDoc(tree)
        return child(c, tree, root, name)
            ?: if (create) DocumentsContract.createDocument(c.contentResolver, root, DIR, name) else null
    }

    /** after the folder is chosen: make saves/ and roms/; false when the folder cannot be written */
    fun setup(c: Context, tree: Uri): Boolean = try {
        dir(c, tree, SAVES, true) != null && dir(c, tree, ROMS, true) != null
    } catch (_: Exception) { false }

    /** where the ROM picker should open: <folder>/roms, else the folder itself */
    fun romsDir(c: Context): Uri? = try {
        RoomPrefs.folderUri(c)?.let { dir(c, it, ROMS, false) ?: rootDoc(it) }
    } catch (_: Exception) { null }

    fun read(c: Context, romName: String): ByteArray? = try {
        val tree = RoomPrefs.folderUri(c)
        val d = tree?.let { dir(c, it, SAVES, false) }
        val f = if (tree != null && d != null) child(c, tree, d, saveName(romName)) else null
        f?.let { u -> c.contentResolver.openInputStream(u)?.use { it.readBytes() } }?.takeIf { it.isNotEmpty() }
    } catch (_: Exception) { null }

    fun write(c: Context, romName: String, data: ByteArray): Boolean = try {
        val tree = RoomPrefs.folderUri(c) ?: throw IllegalStateException()
        val d = dir(c, tree, SAVES, true) ?: throw IllegalStateException()
        val name = saveName(romName)
        val f = child(c, tree, d, name)
            ?: DocumentsContract.createDocument(c.contentResolver, d, "application/octet-stream", name)
            ?: throw IllegalStateException()
        c.contentResolver.openOutputStream(f, "wt")?.use { it.write(data) } != null
    } catch (_: Exception) { false }

    /** the folder's name for the main screen */
    fun label(c: Context): String? = try {
        RoomPrefs.folderUri(c)?.let { tree ->
            c.contentResolver.query(rootDoc(tree), arrayOf(DocumentsContract.Document.COLUMN_DISPLAY_NAME),
                null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else null }
        }
    } catch (_: Exception) { null }
}
