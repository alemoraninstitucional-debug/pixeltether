#!/bin/bash
# usage: gg_commit.sh "message" paths...   (commits in src/gambatte)
cd /root/gbl/v07/src/gambatte || exit 1
MSG="$1"; shift
git add -- "$@"
git -c user.name=pixeltether -c user.email=dev@pixeltether.local commit -q -m "$MSG

Co-Authored-By: Claude Sonnet <noreply@anthropic.com>" && git log --oneline | head -3
