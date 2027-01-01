# PixelTether lockstep link cores: make [CC=...] [OUT=dir]  ->  $(OUT)/{nes,snes,neogeo,psxvk,psxgl,n64,n64vk,n64gl}_pixeltether_libretro.so
CC ?= gcc
OUT ?= .
PTH_DIR ?= ../pt_host
CFLAGS ?= -O2
CFLAGS += -fPIC -Wall -Wno-unused-function -std=gnu99 -fvisibility=hidden -I. -I$(PTH_DIR)/include
LDFLAGS += -shared -Wl,--version-script=link.T -Wl,-z,defs
LIBS = -ldl -lpthread

PTH_SRCS = $(PTH_DIR)/src/client.c $(PTH_DIR)/src/proto.c $(PTH_DIR)/src/crypto.c \
           $(PTH_DIR)/src/pair.c $(PTH_DIR)/src/trust.c
DEPS = ptlock.c ptlock_cfg.h pt_linkinfo.h $(PTH_SRCS) \
       $(PTH_DIR)/include/pth_client.h $(PTH_DIR)/include/pth_proto.h $(PTH_DIR)/include/pth_crypto.h

all: $(OUT)/nes_pixeltether_libretro.so $(OUT)/snes_pixeltether_libretro.so \
     $(OUT)/neogeo_pixeltether_libretro.so $(OUT)/psxvk_pixeltether_libretro.so $(OUT)/psxgl_pixeltether_libretro.so \
     $(OUT)/n64_pixeltether_libretro.so $(OUT)/n64vk_pixeltether_libretro.so $(OUT)/n64gl_pixeltether_libretro.so

$(OUT)/nes_pixeltether_libretro.so: $(DEPS)
	$(CC) $(CFLAGS) -DPTL_SYS_NES -o $@ ptlock.c $(PTH_SRCS) $(LDFLAGS) $(LIBS)
$(OUT)/snes_pixeltether_libretro.so: $(DEPS)
	$(CC) $(CFLAGS) -DPTL_SYS_SNES -o $@ ptlock.c $(PTH_SRCS) $(LDFLAGS) $(LIBS)
$(OUT)/neogeo_pixeltether_libretro.so: $(DEPS)
	$(CC) $(CFLAGS) -DPTL_SYS_NEOGEO -o $@ ptlock.c $(PTH_SRCS) $(LDFLAGS) $(LIBS)
$(OUT)/psxvk_pixeltether_libretro.so: $(DEPS)
	$(CC) $(CFLAGS) -DPTL_SYS_PSXVK -o $@ ptlock.c $(PTH_SRCS) $(LDFLAGS) $(LIBS)
$(OUT)/psxgl_pixeltether_libretro.so: $(DEPS)
	$(CC) $(CFLAGS) -DPTL_SYS_PSXGL -o $@ ptlock.c $(PTH_SRCS) $(LDFLAGS) $(LIBS)
$(OUT)/n64_pixeltether_libretro.so: $(DEPS)
	$(CC) $(CFLAGS) -DPTL_SYS_N64 -o $@ ptlock.c $(PTH_SRCS) $(LDFLAGS) $(LIBS)
$(OUT)/n64vk_pixeltether_libretro.so: $(DEPS)
	$(CC) $(CFLAGS) -DPTL_SYS_N64VK -o $@ ptlock.c $(PTH_SRCS) $(LDFLAGS) $(LIBS)
$(OUT)/n64gl_pixeltether_libretro.so: $(DEPS)
	$(CC) $(CFLAGS) -DPTL_SYS_N64GL -o $@ ptlock.c $(PTH_SRCS) $(LDFLAGS) $(LIBS)

clean:
	rm -f $(OUT)/*_pixeltether_libretro.so
