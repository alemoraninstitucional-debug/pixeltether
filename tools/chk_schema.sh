#!/bin/bash
cd ~/gbl/v07/src/app/pixeltether
grep -n -E "default_for|can_restore|\"defaults\"|'defaults'|menu_pause|warnings" ui/*.py | head -40
