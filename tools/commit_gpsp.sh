#!/bin/bash
# commit_gpsp.sh "<subject>" ["<body>"]  (local repo only; never pushed)
cd ~/gbl/v07/src/gpsp || exit 1
git add -A
msg="${1:-wip}"
[ -n "$2" ] && msg="$msg

$2"
msg="$msg

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git -c user.name=alemoraninstitucional-debug -c user.email=355136353+alemoraninstitucional-debug@users.noreply.github.com commit -qm "$msg"
git log --oneline | head -3
git status --short | head -5
