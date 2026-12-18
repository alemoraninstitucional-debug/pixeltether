#!/bin/bash
cd ~/gbl/v07/src/app/pixeltether/backend/tests && python3 -m unittest test_cores_package 2>&1 | tail -15
