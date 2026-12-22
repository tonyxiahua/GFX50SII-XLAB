#!/bin/zsh -f
# The Mac kit puts its scripts in Mac/ and the launcher next to the two drop folders.
export PATH="/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin"
if ! command -v ffmpeg >/dev/null || ! command -v ffprobe >/dev/null; then
    print -u2 "此 Mac 未找到 FFmpeg 或 ffprobe。请保留两段原片。"
    exit 1
fi
base="${0:A:h}"
if [[ -f "$base/Mac/compare_camera_movies.py" ]]; then
    program="$base/Mac/compare_camera_movies.py"
    folder="$base"
else
    program="$base/compare_camera_movies.py"
    folder=$(/usr/bin/osascript -e 'POSIX path of (choose folder with prompt "请选择 Mac 上含 01-STD 和 02-8T 的对照目录")') || exit 1
fi
print "正在核对 01-STD 和 02-8T 的原片。完成后会在对照目录新建一份文本报告。"
exec /usr/bin/python3 -IB "$program" --folder "$folder" --save
