#!/bin/zsh -f
# File checks run entirely on internal copies. No changes to audio output or SD media.
export PATH="/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin"
for bin in python3 ffprobe ffmpeg swiftc; do
    if ! command -v "$bin" >/dev/null; then
        print -u2 "找不到 $bin。请安装 Xcode 命令行工具和 FFmpeg 后再试。"
        exit 1
    fi
done
if (( $# == 0 )); then
    trial=""
    mode=$(/usr/bin/osascript -e 'set answers to choose from list {"60P · FULL HD 1920×1080", "60P · 4K 3840×2160", "原厂双录 · SD 与 HDMI", "首轮 · 1920×1080", "首轮 · 2656×1494", "首轮 · 4K 3840×2160", "单段 MOV 播放"} with prompt "选择验收方式。先将原片复制到 Mac 内置盘。" default items {"60P · FULL HD 1920×1080"}' -e 'if answers is false then return ""' -e 'return item 1 of answers') || exit 1
    case "$mode" in
        "60P · FULL HD 1920×1080") trial=fhd60 ;;
        "60P · 4K 3840×2160") trial=uhd60 ;;
        "原厂双录 · SD 与 HDMI") trial=hdmi ;;
        "首轮 · 1920×1080") trial=fhd ;;
        "首轮 · 2656×1494") trial=2656 ;;
        "首轮 · 4K 3840×2160") trial=uhd ;;
        "单段 MOV 播放")
            file=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "选择内置盘上的 MOV 副本")') || exit 1
            set -- -- "$file" ;;
        *) exit 0 ;;
    esac
    if [[ "$trial" == hdmi ]]; then
        first=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "第一段 · 机内 FHD 29.97P 原片的内置盘副本")') || exit 1
        second=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "第二段 · HDMI 外录 FHD 29.97P 10-bit 4:2:2 主文件的内置盘副本")') || exit 1
        set -- --trial "$trial" -- "$first" "$second"
    elif [[ "$trial" == fhd60 || "$trial" == uhd60 ]]; then
        first=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "第一段 · 1080/29.97P 原厂对照 MOV 副本")') || exit 1
        second=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "第二段 · 60P，160 Mbps，2 秒，连续运动目标，有声音的 MOV 副本")') || exit 1
        set -- --trial "$trial" -- "$first" "$second"
    elif [[ "$trial" == uhd ]]; then
        first=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "第一段 · 摄像模式 1080/29.97P 对照原片")') || exit 1
        second=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "第二段 · 4K 2160/29.97P，80 Mbps，2 秒试录原片")') || exit 1
        set -- --trial uhd -- "$first" "$second"
    elif [[ -n "$trial" ]]; then
        first=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "第一段 · 视频内录关闭时的普通 FHD 29.97P 原片")') || exit 1
        second=$(/usr/bin/osascript -e 'POSIX path of (choose file with prompt "第二段 · 视频内录 29.97P，80 Mbps，2 秒，自动，试录原片")') || exit 1
        set -- --trial "$trial" -- "$first" "$second"
    fi
    print "正在完整解码并静音播放，结束后会跳转续播。不会改动原片。"
fi
exec /usr/bin/python3 -IB "${0:A:h}/check_playback.py" "$@"
