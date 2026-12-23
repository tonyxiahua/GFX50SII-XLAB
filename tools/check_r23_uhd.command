#!/bin/zsh -f
# Only read a local MOV copy. The generic playback command also checks live playback.
export PATH="/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin"
if ! command -v ffprobe >/dev/null || ! command -v ffmpeg >/dev/null; then
    print -u2 "请在已安装 FFmpeg 的 Mac 上检查未转码的本地副本。"
    exit 1
fi
if (( $# == 0 )); then
    file=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "选择已复制到内置盘的 4K 原始 MOV。请保留卡上原件。")') || exit 1
    set -- "$file"
fi
print "正在逐帧检查 4K 原片、时间码和音轨。中心预览单列为诊断，不能通过全画面验收。"
exec /usr/bin/python3 -IB "${0:A:h}/check_r23_video.py" --uhd --signal -- "$@"
