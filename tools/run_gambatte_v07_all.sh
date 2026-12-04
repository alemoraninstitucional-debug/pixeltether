#!/bin/bash
cd /root/gbl/v07 && bash tools/t_gambatte_all.sh buster > logs/gambatte-v07-all.log 2>&1
grep -E "TOTAL|MAX GLIBC|FAILED|BUILD" logs/gambatte-v07-all.log > logs/gambatte-v07-summary.log
echo FINISHED >> logs/gambatte-v07-summary.log
