#!/bin/zsh -f
# Open a local MOV copy in the read-only checker or accept paths as arguments.
export PATH="/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin"
if (( $# == 0 )); then
    selected=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "请选择已拷到 Mac 内置磁盘的 MOV 或 MP4 副本")') || exit 1
    set -- "$selected"
fi
if ! command -v ffprobe >/dev/null; then
    print -u2 "这台 Mac 未找到 FFprobe。请保留原片，改用已安装 FFmpeg 的电脑检查。"
    exit 1
fi
print "正在逐帧检查。不会修改视频文件。"
exec /usr/bin/python3 -IB "${0:A:h}/check_camera_movie.py" -- "$@"
