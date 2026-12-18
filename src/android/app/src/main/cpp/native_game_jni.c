/* Retired: Native game modules (starting with libmelee.so) link SDL 3.4.10 statically and are hosted
 * directly by NativeGameActivity (subclassing org.libsdl.app.SDLActivity with dev.encounter.aurora.AuroraSurface).
 *
 * There is one loading path only: SDLActivity.loadLibraries() loads files/native/<id>/lib<id>.so via System.load(),
 * and SDL invokes SDL_main directly. A separate dlopen() / ANativeWindow / ptng_game_main loader in libpthost_jni.so
 * conflicts with SDL3's lifecycle and has been removed from CMakeLists.txt.
 *
 * See ptng_android.h for the PTNG 8-byte pad ABI contract (ptng_set_local_pad). */
