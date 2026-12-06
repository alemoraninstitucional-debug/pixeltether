# PixelTether lockstep link cores: make [CC=...] [OUT=dir]  ->  $(OUT)/{nes,snes,neogeo}_pixeltether_libretro.so
CC ?= gcc
OUT ?= .
CFLAGS ?= -O2
CFLAGS += -fPIC -Wall -Wno-unused-function -std=gnu99 -fvisibility=hidden
LDFLAGS += -shared -Wl,--version-script=link.T -Wl,-z,defs
LIBS = -ldl -lpthread

all: $(OUT)/nes_pixeltether_libretro.so $(OUT)/snes_pixeltether_libretro.so $(OUT)/neogeo_pixeltether_libretro.so

$(OUT)/nes_pixeltether_libretro.so: ptlock.c ptlock_cfg.h
	$(CC) $(CFLAGS) -DPTL_SYS_NES -o $@ ptlock.c $(LDFLAGS) $(LIBS)
$(OUT)/snes_pixeltether_libretro.so: ptlock.c ptlock_cfg.h
	$(CC) $(CFLAGS) -DPTL_SYS_SNES -o $@ ptlock.c $(LDFLAGS) $(LIBS)
$(OUT)/neogeo_pixeltether_libretro.so: ptlock.c ptlock_cfg.h
	$(CC) $(CFLAGS) -DPTL_SYS_NEOGEO -o $@ ptlock.c $(LDFLAGS) $(LIBS)

clean:
	rm -f $(OUT)/*_pixeltether_libretro.so
