#!/bin/zsh -f
export PATH="/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin"
set -eu
if (( $# == 0 )); then
    file=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "选择拍摄计时条的 2、5 或 10 秒 60P 原始 MOV 内置盘副本")') || exit 1
    set -- "$file"
fi
print "正在核对画面里的毫秒时间和 MOV 的实际画面间隔。"
exec /usr/bin/python3 -IB "${0:A:h}/check_optical_60.py" -- "$@"
