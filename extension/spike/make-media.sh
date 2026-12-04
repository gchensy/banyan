#!/usr/bin/env bash
# Test media for the fill spike: two 3:4 images, a 16:9 image and 8-second 9:16 / 16:9 videos, each
# saying "Banyan 预填测试". Needs ffmpeg and a CJK font (Noto Sans CJK by default).
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p media
FONT="${FONT:-/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc}"
label() { echo "drawtext=fontfile=$FONT:text='$1':fontcolor=white:fontsize=72:x=(w-text_w)/2:y=(h-text_h)/2"; }
ff() { ffmpeg -loglevel error -y "$@"; }
ff -f lavfi -i "color=c=0x2f855a:s=900x1200" -frames:v 1 -vf "$(label 'Banyan 预填测试 1')" media/test-3x4-a.png
ff -f lavfi -i "color=c=0x2b6cb0:s=900x1200" -frames:v 1 -vf "$(label 'Banyan 预填测试 2')" media/test-3x4-b.png
ff -f lavfi -i "color=c=0x805ad5:s=1280x720" -frames:v 1 -vf "$(label 'Banyan 预填测试 横图')" media/test-16x9.jpg
for size in 720x1280:test-9x16 1280x720:test-16x9; do
  ff -f lavfi -i "testsrc2=s=${size%%:*}:r=30:d=8" -f lavfi -i "anullsrc=r=44100:cl=stereo" -t 8 \
    -vf "$(label 'Banyan 预填测试')" -c:v libx264 -pix_fmt yuv420p -c:a aac -shortest "media/${size##*:}.mp4"
done
ls -la media
