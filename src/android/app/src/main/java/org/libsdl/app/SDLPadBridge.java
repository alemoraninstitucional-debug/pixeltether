package org.libsdl.app;

/**
 * Package-private bridge exposing SDL3's {@link SDLControllerManager} JNI joystick methods
 * so the on-screen GameCube pad can feed a virtual SDL gamepad without modifying upstream SDL3 Java files.
 */
public final class SDLPadBridge {
    private SDLPadBridge() {}

    public static void addJoystick(
            int deviceId,
            String name,
            String desc,
            int vendorId,
            int productId,
            int buttonMask,
            int naxes,
            int axisMask,
            int nhats) {
        SDLControllerManager.nativeAddJoystick(
                deviceId,
                name,
                desc,
                vendorId,
                productId,
                buttonMask,
                naxes,
                axisMask,
                nhats,
                false,
                false,
                false,
                false);
    }

    public static void removeJoystick(int deviceId) {
        SDLControllerManager.nativeRemoveJoystick(deviceId);
    }

    public static boolean padDown(int deviceId, int keyCode) {
        return SDLControllerManager.onNativePadDown(deviceId, keyCode, 0);
    }

    public static boolean padUp(int deviceId, int keyCode) {
        return SDLControllerManager.onNativePadUp(deviceId, keyCode, 0);
    }

    public static void joyAxis(int deviceId, int axis, float value) {
        SDLControllerManager.onNativeJoy(deviceId, axis, value);
    }
}
