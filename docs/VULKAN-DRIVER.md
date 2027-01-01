# The Vulkan driver the app offers

From v0.10.25 the console app can bring a Vulkan driver to a console that has none: malisx2 0.8.1 (MIT), from `drivers/vulkan-malisx2-0.8.1`
of this repository, 5.9 MB. It is offered in *Cores > Install and update cores*, always as a question, and only when all it needs is there.
SP Kit brings the same driver to muOS: where it is installed nothing is offered.

**Not run on a console yet as installed by this app.** The same file, installed by SP Kit, is the one our Vulkan cores have run with on an RG34XX-SP (H700).

## What it needs

From its own source (v0.8.1: `src/kbase/context.c`, `src/vk/mali_physical_device.c`) and the file's own headers.

| | Needed | How the app looks |
|---|---|---|
| Kernel driver | ARM's kbase, job manager interface 11.7 or newer. Not Panfrost, not Panthor | asks `/dev/mali0` its version |
| GPU | Mali architecture 7: G31, G51, G52, G76. Architecture 9: G57, G68, G77, G78 | the product number in `gpuinfo` |
| System | 64-bit RetroArch, glibc 2.34, libdrm, libstdc++, libgcc | asks the system |
| It draws | | a triangle in a process of its own, the picture read back and checked |

The driver also has code for newer GPUs (G310 to G725), with another kernel interface. The app does not offer it there.
The version of the kernel itself does not matter, only its Mali driver.

## Which consoles

What the sources say. Only the first row has run on a real console.

| Chip and GPU | System | Mali interface | Should it work |
|---|---|---|---|
| H700, G31 | muOS 2612, kernel 4.9 | accepted by the driver | yes: it runs there through SP Kit |
| RK3326, G31 | dArkOS, kernel 4.4 | 11.7 (r12p0), the oldest accepted | should; not tried |
| RK3326, G31 | ArkOS, kernel 4.4 | 11.7 | no: Ubuntu 19.10 has glibc 2.30 |
| RK3326, G31 | muOS port for R36S | newer | not needed: it has ARM's own Vulkan driver |
| RK3566, G52 | dArkOS, Rockchip kernel 5.10 | 11.47 in Rockchip's current 5.10 | should; not tried |
| RK3566, G52 | ArkOS | not looked up | no: same glibc |
| Any | systems with Panfrost (mainline kernels) | none | no: that is another kernel driver. Mesa may have its own Vulkan there |
| Any | 32-bit RetroArch | | no: the official driver is 64-bit only |

ArkOS's interface number is the one of its author's kernel source (branch `rg351`); a system built from another one may differ, which is why
the app asks the kernel instead of using this table.

## Where it goes

`conf/cores/vkdriver` in the app's folder and, when a Vulkan core is installed, next to the cores as `malisx2_pixeltether_driver.so` and
`gbm_pixeltether_driver.so`. Only PixelTether's Vulkan cores (1.6.1 or newer) look for it there, after every other driver:
the system's own, ARM's `libmali`, each one registered in `icd.d`, and SP Kit's. Each is tried by drawing with it, so a console that already has
one that works (the muOS port for the R36S, for example) keeps it and is offered nothing. No system file and
no loader setting is changed. 

## Taking it out

*Cores > Restore original cores > Remove the Vulkan driver* (from 0.10.26). It is there only where this app put the driver; one from SP Kit or the
system is removed where it came from. With the driver go the Vulkan cores this app installed (N64, PS1), their defaults, list entries and
RetroArch settings, the copies it downloaded and the notes those cores wrote. Games, saves, and the OpenGL cores stay, and so does
SwanStation's shader cache, whose name other SwanStation cores use too. If muOS still opens games with one of these cores it says so and changes
nothing: muOS's own assignment files are not edited.

*Uninstall PixelTether cores*, in the same place, takes out every core this app installed.

The driver and the record of what was installed are in `conf`, which an app update keeps, so both options also work after updating, also when a
later version brings another driver.

If it does not draw right it is deleted at once, OpenGL is used, and it is not offered again until the kernel or the driver changes.
