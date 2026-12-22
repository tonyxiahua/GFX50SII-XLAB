# GFX50S II 2.12 视频模式实验

2026-12-21 · Mac / XP4 / Dynarmic · [构建与回放](../mac-emulator/README.md#视频模式)

## 结果与复查

通过 [Mac 启动器](../mac-emulator/README.md#视频模式)回放。原厂 2.12 和 R23 RC1 都显示 FHD 29.97 待机画面、MIC 表和剩余时间。两者的 `movie-menu`、`movie-mode` 截图分别逐字节一致。将虚拟拨杆置高可以切回照片取景，通道 4、8 均停止传输。

在 `movie-mode` 后加 `--keys` 可以切换帧率。每个 `d` 下移一项，`o` 确认，四个点留出重设时间，`s` 半按回到待机。每次用新的 `--out` 路径。首行取自默认待机，其余行均在新会话内选择。

| 原厂画面 | 场景与附加键 | +0x194 低 16 位 | +0x198 低 16 位 | 54 MHz 假设下的计算值 |
| --- | --- | ---: | ---: | ---: |
| FHD 29.97 | `movie` | 1560 | 1155 | 29.9700 |
| FHD 25 | `movie-mode --keys do....s` | 1728 | 1250 | 25.0000 |
| FHD 24 | `movie-mode --keys ddo....s` | 1800 | 1250 | 24.0000 |
| FHD 23.98 | `movie-mode --keys dddo....s` | 1950 | 1155 | 23.9760 |

计算为 `54,000,000 / (A × B)`，A、B 是上表两列低位值。54 MHz 是根据模拟器时基和已知档位选用的假设。这里只对照取景界面和程序要求的时序，未测传感器帧率，无法推断带宽余量。

R23 的 `movie-film` 打开[视频专用胶片模拟](https://fujifilm-dsc.com/en/manual/gfx50s-ii/menu_shooting/image_quality_setting_movie/index.html)，选框位于 CineStill 800T。加 `--keys o....s` 确认，返回 FHD 29.97 待机画面，右边的 STD 变为 8T。没有证明视频使用了 800T 的色彩处理或 JPEG 光晕算法。

## 拨杆和声音

在原有 `live` 场景结束后等 700 ms，向虚拟机发送一次 `GPIO 7.5 = low` 并保持。只改变这一个输入即可复现旧构建的报错。模拟器在切换显示后约两秒停止，原因是 XP4 DMA 通道 4 从 `0xfff4f000` 请求 5760 字节的链式传输，原来的 GFX50S II 配置没有声明这种音频请求。只找成功输出的截图会漏掉这条线索。

新版在机型配置中启用上游已有的静音模型。通道 4 和 8、每秒 384000 字节和链尾中断参考同平台 X-T4 模型。5760 字节按这个假设相当于 15 ms。没有接入麦克风或音频输出，也没有测量真机的传输时序。没有改 DAT、R23 记录、传感器时钟或 HDMI 参数。

- 主配置在 `mac-emulator/patches/gfx50s2-212.patch` 中的 `catalog/bodies/gfx50s2/body.json`，构建时由 `pin.json` 校验。
- 按键脚本在 `mac-emulator/run.py` 的 `timeline`。两个启动器共用场景和报告字段。每次从新建的虚拟设置启动。
- `movie_audio` 来自 XP4 DMA 通道的累计完成块数。照片取景对照为 0 / 0。块数不能换算为影片帧数。`timing_words` 来自传感器命令模块末次写入值，实际时钟和读出模式仍待确认。

## 虚拟快门

模拟器没有安装镜头。初始设置下在视频待机画面全按快门，末帧没有出现录像计时。通过[按钮/拨盘设置](https://fujifilm-dsc.com/en/manual/gfx50s-ii/menu_setup/button-dial_setting/)将“无镜头拍摄”从关改到开，重新进入视频取景。虚拟 S1 按下 400 ms 后按下 S2，300 ms 后松开 S2，再过 100 ms 松开 S1。基础模型在 CPU3 写 `0xffe00050` 时停止。此地址与上游 XP4 Mali-V61 模型的复位寄存器（基址加 `0x50`）相符。

只有 `movie-probe` 场景设置 `GFX50S2_VPU_PROBE=1`。它用同平台模型模拟队列、中断和控制响应，未指定 H.264 或 H.265 编码器。启动器会清掉外部传入的同名变量，其他场景不加载这个外设。队列位置、中断号和响应延迟参考 X-T4，尚未独立核对真机。

原厂 2.12 的单次完整回放为 98.25 个虚拟秒。按下快门后，视频单元共收到 11 条消息，回答 6 条。收到的消息包括 JOB × 1、SET_OPTION × 4、GO × 1、编号 3003 的输入消息 × 3、输出缓冲区消息 3002 × 2。模型没有看到 3001 图像帧，`frames_seen=0`，`encoded=0`。另从 94.75 秒的待机快照重复同一组快门动作，将观察窗口从 3.5 秒延至 14.5 秒，红点出现，计时仍在零，消息数不变。快照已清理。

R23 RC1 同样收到 11 条、回答 6 条，`go=true`、`frames_seen=0`、`encoded=0`。两次启动诊断均使用默认 STD，不是 8T 录制试验。到这里可以确认应用发出了启动请求。还不能断定第一帧未到达的原因。下一步优先对照视频输入队列中 3003 和 3001 消息、传感器与缩放器完成事件、输出缓冲区的就绪条件。

[运行摘要](../mac-emulator/examples/movie-checks.json)中 `audio-only` 是先完成音频适配的中间构建，`probe-capable` 是仓库最终补丁。最终版的原厂帧率列表和 R23 选中 8T 的待机画面与中间版逐字节一致。图像摘要只用于检查同一输入和时间线的回放。

## 如何判断录制能力

[机型规格](https://www.fujifilm-x.com/global/products/cameras/gfx50s-ii/)给出 1920×1080、MOV、H.264 Long GOP、50 Mbps。[视频设置手册](https://fujifilm-dsc.com/en/manual/gfx50s-ii/menu_shooting/movie_setting/index.html)列出四档帧率，另有固定 1.1 倍裁切、斑马纹和 Full HD HDMI 输出。关闭 HDMI 信息显示时，手册注明是 4:2:2 10-bit 外部输出。这里没有接入 HDMI 设备。

当前 GFX50S II 配置没有启用上游 `xp4_video` 编码预设。同一版上游的 `crates/emulator-xp4-board/src/catalog.rs` 对 H.264 示例写死 3840×2160，`crates/emulator-xp4-video/src/mali_v61.rs` 说明编码时生成灰色 IDR 帧，忽略输入像素。不能拿这种输出证明机身支持 4K、实际码率、胶片效果或读出速度。

分辨率和帧率的后续实验应先核对标准 1080p 路径。记录开始后观察固件主动给出的宽高、行跨度、帧时间和目标码率，再比较不同档位。即使能生成模拟文件，仍须区分模拟器代填的字段和固件请求。真机拍摄、掉帧、温升与稳定性由机主另行验收。
