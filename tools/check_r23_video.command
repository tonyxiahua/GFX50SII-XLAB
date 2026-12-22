#!/bin/zsh -f
# Open a local MOV copy in the read-only checker or accept paths as arguments.
export PATH="/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin"
if (( $# == 0 )); then
    selected=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "请选择已拷到 Mac 内置磁盘的 R23 Video V1 原始 MOV 副本")') || exit 1
    set -- "$selected"
fi
if ! command -v ffprobe >/dev/null || ! command -v ffmpeg >/dev/null; then
    print -u2 "这台 Mac 需要 ffprobe 和 ffmpeg。请保留原片，改用已安装 FFmpeg 的电脑检查。"
    exit 1
fi
print "正在检查 V1 视频、声音和时间码。不会修改视频文件。"
exec /usr/bin/python3 -IB "${0:A:h}/check_r23_video.py" --signal -- "$@"
