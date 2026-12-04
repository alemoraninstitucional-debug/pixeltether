#!/usr/bin/env python3
"""PixelTether - Plug & Play & Transfer. UI entry point (Python 3.7+, stdlib + SDL2 via ctypes).

Run:  python3 pixeltether.py [--windowed 720x480]
Env:  PIXELTETHER_PTCTL (backend CLI override), PIXELTETHER_CONF_DIR, PIXELTETHER_STATUS,
      PIXELTETHER_WINDOWED=WxH, PIXELTETHER_SWAP_AB=1,
      PIXELTETHER_LOG_DIR (log dir), PIXELTETHER_DEBUG=1 (debug log). Log: pixeltether.log + stderr.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

if __name__ == "__main__":
    from ui.runner import main
    sys.exit(main())
