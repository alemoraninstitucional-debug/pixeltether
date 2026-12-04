#!/bin/bash
set -e
P=~/gbl/v05/fuentes/proyecto/gpsp-link-generico
cd ~/gbl/v07/src
rm -rf gpsp && cp -a up-gpsp/gpsp gpsp && cd gpsp
git init -q . && git add -A && git -c user.name=gbl -c user.email=gbl@local commit -qm "upstream gpsp 5819380c"
patch -p1 -s < $P/gpsp-link-generico.patch
git add -A && git -c user.name=gbl -c user.email=gbl@local commit -qm "v0.5 gpsp-link-generico.patch"
patch -p1 -s < $P/frontend-headless.patch
git add -A && git -c user.name=gbl -c user.email=gbl@local commit -qm "v0.5 frontend-headless.patch"
git log --oneline
