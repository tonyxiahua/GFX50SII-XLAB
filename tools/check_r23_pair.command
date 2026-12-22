#!/bin/zsh -f
# Keep both originals on the Mac and inspect them read-only.
export PATH="/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin"
if ! command -v ffprobe >/dev/null || ! command -v ffmpeg >/dev/null; then
    print -u2 "这台 Mac 需要 ffprobe 和 ffmpeg。请保留未转码的原片。"
    exit 1
fi
if (( $# == 0 )); then
    first=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "第一段 · 请选择内置盘上 「视频内录」关闭时的 FHD 对照原片")') || exit 1
    second=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "第二段 · 请选择内置盘上 「视频内录」开启后 80 Mbps / 2 秒 / 自动 试录的原片")') || exit 1
    set -- "$first" "$second"
fi
print "正在按 FHD、2656×1494 顺序核对两段录像，不会改动文件。"
exec /usr/bin/python3 -IB "${0:A:h}/check_r23_video.py" --first-trial --signal -- "$@"
