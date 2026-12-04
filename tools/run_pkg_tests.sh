#!/bin/sh
cd /root/gbl/v07/src/app/pixeltether/backend/tests && python3 -m unittest discover -p 'test_firmware_*.py' -v 2>&1 | tail -n 15
python3 -m unittest discover -p 'test_cores_*.py' -v 2>&1 | tail -n 40
