#!/bin/zsh -f
# Only inspect existing local files. Never rewrite containers or frame rates.
export PATH="/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin"
set -eu
for bin in python3 ffmpeg ffprobe; do
    if ! command -v "$bin" >/dev/null; then
        print -u2 "缺少 $bin。请安装 Xcode 命令行工具和 FFmpeg。"
        exit 1
    fi
done
typeset -a length_args
length_args=()
if (( $# == 0 )); then
    length=$(/usr/bin/osascript -e 'set sec to choose from list {"2", "5", "10"} with prompt "机身第 3/3 页设置的自动停止秒数" default items {"2"}' -e 'if sec is false then return ""' -e 'return item 1 of sec') || exit 1
    [[ "$length" == 2 || "$length" == 5 || "$length" == 10 ]] || exit 1
    length_args=(--seconds "$length")
    file=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "选择 Mac 内置盘上的 60P 原始 MOV 副本")') || exit 1
    set -- "$file"
fi
print "正在检查 60P MOV 的逐帧画面、时间码和声音轨。请用持续运动目标拍摄。"
exec /usr/bin/python3 -IB "${0:A:h}/check_r23_video.py" --sixty --signal "${length_args[@]}" -- "$@"
