"""Fake sysfs / procfs / configfs trees of real USB-C consoles (test fixtures only, never packaged).

Each builder writes a complete tree under `root` and returns (env, expect):
  env    = PT_* variables that point the backend at the tree (use with mock.patch.dict(os.environ, env))
  expect = what the generic detection must find on it.

  miyoo_flip_knulli  RK3566, Rockchip BSP kernel 5.10: otg_mode on the OTG phy, host-only phy reads UNKNOWN,
                     everything built in (no /lib/modules gadget dir), configfs NOT mounted
  rk3566_mainline    RK3566 mainline-like: usb_role switch + typec, gadget modules as .ko files, configfs
                     not mounted, an unrelated role switch and a decoy regulator next to the real ones
  h700_musb          Allwinner H700: musb mode file, one USB power_supply as the only power signal
  configfs_mounted   BSP tree like the Flip, but configfs is already mounted with usb_gadget present
  r36s_rk3326        RK3326: otg_mode on the usb2-phy syscon child, otg-vbus regulator, one USB supply
  r36s_dwc2          the same with the DWC2 driver bound and no role detection: a host-only OTG port (v0.8.1)
"""
import gzip
import os

NAMES = ("miyoo_flip_knulli", "rk3566_mainline", "h700_musb", "configfs_mounted", "r36s_rk3326", "rg353v_darkos",
         "rg35xxh_sunxi")


class _T:
    def __init__(self, root):
        self.root = root
        j = lambda *a: os.path.join(root, "tree", *a)
        self.sys, self.proc, self.udc, self.cfs = j("sys"), j("proc"), j("udc"), j("cfs")
        self.mods, self.mu, self.mountinfo = j("mods"), j("mulink"), j("mountinfo")
        for d in (self.sys, self.proc, self.udc, self.cfs, self.mods, self.mu):
            os.makedirs(d, exist_ok=True)
        open(self.mountinfo, "w").close()

    def w(self, rel, text="", base=None):
        p = os.path.join(base or self.sys, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        return p

    def link(self, rel, target):
        p = os.path.join(self.sys, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        os.symlink(target, p)

    def config(self, *lines):
        with gzip.open(os.path.join(self.proc, "config.gz"), "wt") as f:
            f.write("\n".join(lines) + "\n")

    def filesystems(self, *names):
        self.w("filesystems", "".join("nodev\t%s\n" % n for n in names), base=self.proc)
        self.w("proc/filesystems", "".join("nodev\t%s\n" % n for n in names), base=self.mu)

    def udc_at(self, name, devpath):
        """The UDC as sysfs shows it: /sys/class/udc/<name> -> the controller's platform device."""
        real = os.path.join(self.sys, devpath, "udc", name)
        os.makedirs(real, exist_ok=True)
        self.w(os.path.join(devpath, "udc", name, "state"), "not attached\n")
        os.symlink(real, os.path.join(self.udc, name))

    def reg(self, n, name, state):
        self.w("class/regulator/regulator.%d/name" % n, name + "\n")
        self.w("class/regulator/regulator.%d/state" % n, state + "\n")

    def mulink_root(self):
        os.makedirs(os.path.join(self.mu, "dev/net"), exist_ok=True)
        open(os.path.join(self.mu, "dev/net/tun"), "w").close()
        os.makedirs(os.path.join(self.mu, "dev/bus/usb"), exist_ok=True)
        os.makedirs(os.path.join(self.mu, "sys/bus/usb/devices"), exist_ok=True)

    def internal_wifi(self):
        """The Wi-Fi chip, a USB device on the host-only port (never a muOS-link peer)."""
        for base in (self.sys, os.path.join(self.mu, "sys")):
            for f, v in (("idVendor", "0bda"), ("idProduct", "b733"), ("product", "802.11ac WLAN Adapter")):
                self.w("bus/usb/devices/2-1/" + f, v + "\n", base=base)

    def env(self, **extra):
        e = {"PT_SYS_ROOT": self.sys, "PT_PROC_DIR": self.proc, "PT_UDC_DIR": self.udc, "PT_CONFIGFS": self.cfs,
             "PT_MULINK_ROOT": self.mu, "PT_LIB_MODULES": self.mods, "PT_KERNEL_RELEASE": "5.10.209",
             "PT_MOUNTINFO": self.mountinfo, "PT_HOST_NET": "1", "PT_USB_ROLE_SETTLE": "0", "PT_USB_UDC_WAIT": "0.5",
             "PT_OTG_ROLE_RECHECK": "0"}
        e.update(extra)
        return e


BSP_CONFIG = ("CONFIG_USB_GADGET=y", "CONFIG_USB_LIBCOMPOSITE=y", "CONFIG_USB_CONFIGFS=y", "CONFIG_USB_CONFIGFS_F_FS=y",
              "CONFIG_USB_F_ECM=y", "CONFIG_USB_F_NCM=y", "CONFIG_USB_F_RNDIS=y", "CONFIG_USB_F_FS=y",
              "# CONFIG_USB_FUNCTIONFS is not set", "CONFIG_TUN=y", "CONFIG_USB_DWC3=y")


def _flip_like(t, mounted):
    t.udc_at("fcc00000.dwc3", "devices/platform/usbdrd/fcc00000.dwc3")
    t.w("devices/platform/fe8a0000.usb2-phy/otg_mode", "otg\n")           # the OTG phy (USB-C)
    t.w("devices/platform/fe8b0000.usb2-phy/otg_mode", "UNKNOWN\n")       # host-only phy: never written
    t.reg(1, "otg_switch", "disabled")           # the OTG VBUS output
    t.reg(2, "vcc5v0_host", "enabled")           # internal host port (Wi-Fi)
    t.reg(3, "vcc5v0_usb", "")
    t.reg(4, "boost", "enabled")
    t.w("class/extcon/extcon0/name", "fe8a0000.usb2-phy\n")
    t.w("class/extcon/extcon0/state",
        "USB=0\nUSB-HOST=0\nUSB_VBUS_EN=0\nSDP=0\nCDP=0\nDCP=0\nSLOW-CHARGER=0\n")
    t.w("class/extcon/extcon1/name", "fe8b0000.usb2-phy\n")
    t.w("class/extcon/extcon1/state", "USB-HOST=1\nUSB_VBUS_EN=1\n")
    t.w("class/power_supply/usb/type", "USB\n")
    t.w("class/power_supply/usb/online", "0\n")
    t.w("class/power_supply/ac/type", "Mains\n")
    t.w("class/power_supply/ac/online", "0\n")
    t.config(*BSP_CONFIG)
    t.filesystems("sysfs", "configfs")
    t.w("model", "Powkiddy RGB30\0", base=os.path.join(t.proc, "device-tree"))
    if mounted:
        os.makedirs(os.path.join(t.cfs, "usb_gadget"))
        with open(t.mountinfo, "w") as f:
            f.write("30 25 0:17 / %s rw,relatime - configfs none rw\n" % t.cfs)
    t.mulink_root()
    t.internal_wifi()
    return {"udc": "fcc00000.dwc3", "role_kind": "rk_otg_mode", "role_tail": "fe8a0000.usb2-phy/otg_mode",
            "receive_value": "peripheral", "initial": "otg", "vbus_out": False, "power_in": False, "specific": True,
            "role_method": "otg_mode", "mounted": mounted, "modprobe": [], "net_functions": ["ecm", "ncm", "rndis", "fs"],
            "regulator": "otg_switch"}


def miyoo_flip_knulli(root):
    t = _T(root)
    return t.env(), _flip_like(t, mounted=False)


def configfs_mounted(root):
    t = _T(root)
    return t.env(), _flip_like(t, mounted=True)


def rk3566_mainline(root):
    t = _T(root)
    t.udc_at("fcc00000.usb", "devices/platform/usbdrd3_0/fcc00000.usb")
    # the controller's own role switch, and an unrelated one (sorts first, belongs to another controller)
    t.w("devices/platform/usbdrd3_0/fcc00000.usb/usb_role/fcc00000.usb-role-switch/role", "host\n")
    t.link("class/usb_role/fcc00000.usb-role-switch",
           os.path.join(t.sys, "devices/platform/usbdrd3_0/fcc00000.usb/usb_role/fcc00000.usb-role-switch"))
    t.w("devices/platform/usbhost3_1/fd000000.usb/usb_role/aa-other/role", "host\n")
    t.link("class/usb_role/aa-other", os.path.join(t.sys, "devices/platform/usbhost3_1/fd000000.usb/usb_role/aa-other"))
    os.makedirs(os.path.join(t.sys, "class/typec/port0"))
    t.reg(1, "otg_switch", "enabled")            # decoy: a better name but not linked to the controller
    t.reg(2, "vbus-otg", "disabled")             # the real one: its consumer is the controller
    t.reg(3, "vcc5v0_usb_host", "enabled")
    os.symlink(os.path.join(t.sys, "devices/platform/usbdrd3_0/fcc00000.usb"),
               os.path.join(t.sys, "class/regulator/regulator.2/fcc00000.usb-vbus"))
    t.w("device-tree/usbdrd3_0/usb@fcc00000/dr_mode", "otg\0", base=t.proc)       # NUL-terminated like the real ones
    t.filesystems("sysfs", "configfs")
    rel = os.path.join(t.mods, "5.10.209", "kernel/drivers/usb/gadget")
    for f in ("libcomposite.ko", "function/usb_f_ecm.ko", "function/usb_f_ncm.ko", "function/usb_f_rndis.ko",
              "function/usb_f_fs.ko"):
        t.w(f, "", base=rel)
    t.mulink_root()
    t.internal_wifi()
    return t.env(), {"udc": "fcc00000.usb", "role_kind": "usb_role", "role_tail": "fcc00000.usb-role-switch/role",
                     "receive_value": "device", "initial": "host", "vbus_out": False, "power_in": False,
                     "specific": True, "role_method": "usb_role", "mounted": False,
                     "modprobe": ["libcomposite", "usb_f_ecm", "usb_f_ncm", "usb_f_rndis", "usb_f_fs"],
                     "net_functions": ["ecm", "ncm", "rndis", "fs"], "regulator": "vbus-otg"}


def h700_musb(root):
    t = _T(root)
    t.udc_at("musb-hdrc.4.auto", "devices/platform/soc/musb-hdrc.4.auto")
    t.w("devices/platform/soc/musb-hdrc.4.auto/mode", "peripheral\n")
    t.w("class/power_supply/axp717-usb/type", "USB\n")
    t.w("class/power_supply/axp717-usb/online", "0\n")
    t.w("class/power_supply/axp717-ac/type", "Mains\n")
    t.w("class/power_supply/axp717-ac/online", "0\n")
    t.reg(1, "vcc-usb0", "enabled")              # not an OTG vbus name: never counts
    t.filesystems("sysfs", "configfs")
    rel = os.path.join(t.mods, "5.10.209", "kernel/drivers/usb/gadget")
    for f in ("libcomposite.ko", "function/usb_f_ecm.ko", "function/usb_f_ncm.ko", "function/usb_f_rndis.ko",
              "function/usb_f_fs.ko"):
        t.w(f, "", base=rel)
    t.w("modules.builtin", "kernel/drivers/usb/gadget/function/usb_f_rndis.ko\n", base=os.path.join(t.mods, "5.10.209"))
    t.mulink_root()
    return t.env(), {"udc": "musb-hdrc.4.auto", "role_kind": "musb", "role_tail": "musb-hdrc.4.auto/mode",
                     "receive_value": "peripheral", "initial": "peripheral", "vbus_out": False, "power_in": False,
                     "specific": True, "role_method": "musb", "mounted": False,
                     "modprobe": ["libcomposite", "usb_f_ecm", "usb_f_ncm", "usb_f_fs"],     # rndis is built in
                     "net_functions": ["ecm", "ncm", "rndis", "fs"], "regulator": None}


def r36s_rk3326(root):
    t = _T(root)
    t.udc_at("ff300000.usb", "devices/platform/ff300000.usb")
    t.w("devices/platform/ff2c0000.syscon/ff2c0000.syscon:usb2-phy@100/otg_mode", "otg\n")
    t.reg(1, "otg-vbus", "disabled")
    t.reg(2, "vcc_host", "enabled")
    t.w("class/power_supply/usb/type", "USB\n")
    t.w("class/power_supply/usb/online", "0\n")
    t.config(*BSP_CONFIG)
    t.filesystems("sysfs", "configfs")
    t.mulink_root()
    return t.env(), {"udc": "ff300000.usb", "role_kind": "rk_otg_mode",
                     "role_tail": "ff2c0000.syscon:usb2-phy@100/otg_mode", "receive_value": "peripheral",
                     "initial": "otg", "vbus_out": False, "power_in": False, "specific": True,
                     "role_method": "otg_mode", "mounted": False, "modprobe": [],
                     "net_functions": ["ecm", "ncm", "rndis", "fs"], "regulator": "otg-vbus"}


def r36s_dwc2(root):
    """R36S as its RK3326 BSP shows it: the r36s_rk3326 tree plus the DWC2 driver bound to the OTG
    controller and no role detection (no usb_role / typec / extcon): a host-only OTG port."""
    env, exp = r36s_rk3326(root)
    t = _T.__new__(_T)
    t.sys = env["PT_SYS_ROOT"]
    os.makedirs(os.path.join(t.sys, "bus/platform/drivers/dwc2"), exist_ok=True)
    os.symlink(os.path.join(t.sys, "devices/platform/ff300000.usb"),
               os.path.join(t.sys, "bus/platform/drivers/dwc2/ff300000.usb"))
    return env, dict(exp, host_only=True)


RG353V_CONFIG = ("CONFIG_USB_GADGET=y", "CONFIG_USB_LIBCOMPOSITE=y", "CONFIG_USB_CONFIGFS=y",
                 "CONFIG_USB_CONFIGFS_F_FS=y", "CONFIG_USB_F_FS=y", "CONFIG_USB_F_ACM=y", "CONFIG_USB_F_MASS_STORAGE=y",
                 "CONFIG_USB_F_UVC=y", "# CONFIG_USB_CONFIGFS_ECM is not set", "# CONFIG_USB_CONFIGFS_NCM is not set",
                 "# CONFIG_USB_CONFIGFS_RNDIS is not set", "# CONFIG_USB_CONFIGFS_EEM is not set",
                 "# CONFIG_USB_CONFIGFS_ECM_SUBSET is not set", "# CONFIG_TUN is not set",
                 "CONFIG_USB_NET_CDCETHER=y", "CONFIG_USB_NET_CDC_NCM=y", "CONFIG_USB_USBNET=y", "CONFIG_USB_DWC3=y")


def rg353v_darkos(root, host_drivers=True):
    """RG353V on dArkOS (kernel 5.10.226): configfs mounted with usb_gadget, UDC fcc00000.dwc3, otg_mode role
    control, an otg_switch regulator; NO TUN, NO ECM/NCM/RNDIS/EEM gadget function (only F_FS, ACM, mass
    storage, UVC); functionfs absent from /proc/filesystems (registered lazily); the cdc_ether/cdc_ncm host
    drivers are built in (no /sys/module entry)."""
    t = _T(root)
    exp = _flip_like(t, mounted=True)
    cfg = [c for c in RG353V_CONFIG if host_drivers or ("NET_CDC" not in c and "USBNET" not in c)]
    t.config(*cfg)
    os.unlink(os.path.join(t.mu, "dev/net/tun"))           # CONFIG_TUN is not set: no /dev/net/tun
    env = t.env(PT_KERNEL_RELEASE="5.10.226")
    env.pop("PT_HOST_NET")                                 # decided from the kernel config, not by a test hook
    exp.update(net_functions=["fs"], gadget_net=False, host=host_drivers, can_receive=True,    # via the relay
               can_transmit=True,                   # relay host over usbfs (and the ECM host drivers if built)
               detail="kernel lacks network gadget functions (ECM/NCM/RNDIS) and TUN")
    return env, exp


SUNXI_CONFIG = ("CONFIG_USB_GADGET=y", "CONFIG_USB_LIBCOMPOSITE=y", "CONFIG_USB_CONFIGFS=y",
                "CONFIG_USB_CONFIGFS_F_FS=y", "CONFIG_USB_F_FS=y", "# CONFIG_USB_CONFIGFS_ECM is not set",
                "# CONFIG_USB_CONFIGFS_NCM is not set", "# CONFIG_USB_CONFIGFS_RNDIS is not set",
                "# CONFIG_USB_CONFIGFS_EEM is not set", "CONFIG_TUN=y", "CONFIG_USB_SUNXI_USB=y",
                "CONFIG_USB_SUNXI_HCI=y", "CONFIG_USB_SUNXI_UDC0=y", "CONFIG_USB_SUNXI_USB_MANAGER=y",
                "CONFIG_USB_USBNET=y", "CONFIG_USB_NET_CDCETHER=y", "CONFIG_USB_NET_CDC_NCM=y",
                "CONFIG_USB_NET_CDC_SUBSET=y", "CONFIG_USB_NET_ZAURUS=y", "CONFIG_USB_NET_NET1080=y",
                "# CONFIG_USB_NET_RNDIS_HOST is not set")


def rg35xxh_sunxi(root, role_files=True):
    """RG35XX-H (Allwinner H700 / sun50iw9, BSP kernel 4.9.170), from the field diag: UDC
    5100000.udc-controller, no dwc3 / musb / usb_role / otg_mode; configfs mounted with usb_gadget; F_FS and TUN
    built in, no ECM/NCM/RNDIS/EEM; regulator axp2202-drivevbus (disabled) = VBUS drive; power_supply
    axp2202-usb (USB, online=0); extcon only HEADPHONE and HDMI; sunxi-ehci/ohci hosts at 5200000/5310000/5311000.
    usbc0 (CONFIRMED by the field diag, muOS on RG35XX-H): driver -> "otg manager", attributes driver_override,
    hw_scan_debug, modalias, of_node, otg_role (rw, reads "null"), power/, subsystem, uevent, usb_device, usb_host,
    usb_null. usb_host / usb_device / usb_null / hw_scan_debug (0400) SWITCH THE ROLE WHEN READ and can hang the
    console: nothing may ever open them. CONFIRMED by the second field diag (muOS 2606): usbc0 at
    /sys/devices/platform/soc/usbc0 plus the /sys/bus/platform/devices/usbc0 link (the same file, counted once);
    drivevbus regulator device 5-0034 (AXP PMIC on twi), num_users 0; CONFIG_USB_SUNXI_USB_MANAGER=y; host
    drivers CDCETHER / CDC_NCM / CDC_SUBSET / ZAURUS / NET1080, no RNDIS_HOST. role_files=False: no usbc0."""
    t = _T(root)
    t.udc_at("5100000.udc-controller", "devices/platform/soc/5100000.udc-controller")
    for h in ("5200000.ehci0-controller", "5310000.ehci-controller", "5311000.ohci-controller"):
        t.w("devices/platform/soc/%s/uevent" % h, "DRIVER=sunxi-%s\n" % ("ohci" if "ohci" in h else "ehci"))
    if role_files:                                           # the real usbc0 listing (see the docstring)
        u = "devices/platform/soc/usbc0/"
        os.makedirs(os.path.join(t.sys, "bus/platform/drivers/otg manager"), exist_ok=True)
        os.makedirs(os.path.join(t.sys, "firmware/devicetree/base/soc/usbc0"), exist_ok=True)
        t.w(u + "otg_role", "null\n")
        t.w(u + "driver_override", "(null)\n")
        t.w(u + "modalias", "of:Nusbc0T(null)Callwinner,sunxi-otg-manager\n")
        t.w(u + "uevent", "DRIVER=otg manager\nOF_NAME=usbc0\nOF_COMPATIBLE_0=allwinner,sunxi-otg-manager\n")
        for trap in ("usb_host", "usb_device", "usb_null", "hw_scan_debug"):   # act when READ on hardware
            t.w(u + trap, "READING THIS SWITCHES THE ROLE\n")
        os.makedirs(os.path.join(t.sys, u + "power"), exist_ok=True)
        t.link(u + "driver", os.path.join(t.sys, "bus/platform/drivers/otg manager"))
        t.link(u + "subsystem", os.path.join(t.sys, "bus/platform"))
        t.link(u + "of_node", os.path.join(t.sys, "firmware/devicetree/base/soc/usbc0"))
        t.link("bus/platform/devices/usbc0", os.path.join(t.sys, "devices/platform/soc/usbc0"))
    t.reg(1, "axp2202-drivevbus", "disabled")
    t.w("class/regulator/regulator.1/num_users", "0\n")
    os.makedirs(os.path.join(t.sys, "devices/platform/soc/twi5/i2c-5/5-0034"), exist_ok=True)
    t.link("class/regulator/regulator.1/device", os.path.join(t.sys, "devices/platform/soc/twi5/i2c-5/5-0034"))
    t.reg(2, "axp2202-dcdc1", "enabled")
    t.w("class/power_supply/axp2202-usb/type", "USB\n")
    t.w("class/power_supply/axp2202-usb/online", "0\n")
    t.w("class/power_supply/axp2202-battery/type", "Battery\n")
    t.w("class/power_supply/axp2202-battery/online", "1\n")
    t.w("class/extcon/extcon0/name", "sunxi-codec\n")
    t.w("class/extcon/extcon0/state", "HEADPHONE=0\n")
    t.w("class/extcon/extcon1/name", "sunxi-hdmi\n")
    t.w("class/extcon/extcon1/state", "HDMI=0\n")
    t.config(*SUNXI_CONFIG)
    t.filesystems("sysfs", "configfs", "functionfs")
    t.w("model", "sun50iw9\0", base=os.path.join(t.proc, "device-tree"))
    os.makedirs(os.path.join(t.cfs, "usb_gadget"))
    with open(t.mountinfo, "w") as f:
        f.write("30 25 0:17 / %s rw,relatime - configfs none rw\n" % t.cfs)
    t.mulink_root()
    env = t.env(PT_KERNEL_RELEASE="4.9.170")
    env.pop("PT_HOST_NET")
    return env, {"udc": "5100000.udc-controller", "role_kind": "sunxi_otg_role" if role_files else None,
                 "role_tail": "usbc0/otg_role", "receive_value": "device", "initial": "null", "vbus_out": False,
                 "power_in": False, "specific": True, "role_method": "otg_role" if role_files else None,
                 "mounted": True, "net_functions": ["fs"], "regulator": "axp2202-drivevbus",
                 "can_receive": True, "can_transmit": role_files}


BUILDERS = {"miyoo_flip_knulli": miyoo_flip_knulli, "rk3566_mainline": rk3566_mainline, "h700_musb": h700_musb,
            "configfs_mounted": configfs_mounted, "r36s_rk3326": r36s_rk3326, "rg353v_darkos": rg353v_darkos,
            "rg35xxh_sunxi": rg35xxh_sunxi, "r36s_dwc2": r36s_dwc2}
