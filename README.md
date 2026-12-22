# GFX50S II · 800T 红色光晕

**R23 RC1　/　原厂固件 2.12　/　非官方实验版**

## xlab-tools · R23 Video V1 实验包

**[2656×1494 29.97p 10-bit 4:2:2 试录说明](docs/R23-VIDEO.md)**　只适用于 GFX50S II 2.12。新菜单、ARM 编码器与录像回调已编入本地 SD 启动包。机主尚未在真机测试这一版。GitHub 提供[源码和构建说明](xlab/README.md)、[模拟验收记录](mac-emulator/examples/movie-r23-video.json)与[开发日记](docs/VIDEO-DEVELOPMENT.md)，不提供 V1 二进制下载。

视频设置第 3 页可调开关、80/120/160 Mbps 上限、2/5/10 秒试录和编码方式。第五行显示上次交付帧数或出错阶段。默认关闭。模拟器从 V1 包加载应用后，已通过连续两次快门和 300 帧试录。**AUTO 遇到复杂画面会使用有损的 DC 诊断预览，仅中心区域保留逐像素细节。** 实机采集、吞吐、卡上文件和回放仍待验证。

以下旧版 R23 RC1 下载用于对照，没有 V1 菜单。两套同名文件不可混用。不要进入固件升级界面。

## xlab-tools · Mac 模拟器视频开发

**[从首帧全绿到逐行验收 10-bit 4:2:2](docs/VIDEO-DEVELOPMENT.md)**

现在的模拟录像默认输出 H.264 High 4:2:2 Intra、10-bit MOV。FFmpeg 和 macOS AVFoundation 都必须能读出测试图中逐行交替的色度，以及相差一个码值的四级亮度。早期 4:2:0 只作历史对照，验收失败不会自动降级。

### 模拟相机内录 2656×1494 29.97p

**模拟 ARM 核已完成 10-bit 4:2:2 编码。** 用 `--arm-422` 录制时，2.12 应用从快门启停走到虚拟卡上的三轨 MOV，两组帧缓冲都保留全高色度。用 `--arm-sweep` 录得的 60.060 秒样片共 1800 帧，平均 46.77 Mbps。低位测试覆盖 3,968,064 个画面位置。卡上的每张压缩帧与 ARM 交付的字节一致，两个解码器读出的 10 位分量与缩放器输入一致。

使用 `--arm-grain 240` 加入 240×240 的逐帧彩色颗粒后，已连续录满 900 帧，30.030 秒，视频平均 79.97 Mbps。分辨率和采样格式保持不变。[纹理与停录排查](docs/VIDEO-DEVELOPMENT.md#十六加多少纹理会先碰到限制)记录了从只交付两帧到正常收尾的过程。

这一阶段用的是模拟器合成图、临时 RAM 改动和专用码流通道。提高了模拟 CPU 预算，扩展了模拟宽度字段。V1 后来移除了对临时改动和专用码流通道的依赖，仍需实机验证宽度字段和处理能力。

[录制与复核](mac-emulator/README.md#模拟-arm-内录) · [第一帧为什么又停了](docs/VIDEO-DEVELOPMENT.md#十四把编码移到模拟相机的-arm-核上) · [移动低位测试](docs/VIDEO-DEVELOPMENT.md#十五逐个位置检查低两位) · [ARM 实测数据](mac-emulator/examples/movie-arm422.json)

### 主机编码的规格对照

[整帧复核](docs/VIDEO-DEVELOPMENT.md#十二两边都能播放为什么还要核对整幅画面)在部分历史文件的帧号轮廓发现了本机解码差异。新的 1080p60 和 120 样片改用 x264 `superfast` 重新录制，FFmpeg 默认设置、通用 CPU 设置和苹果解码器读出的整幅画面一致。复核时可加 `--full-frame`。

已验证的 4:2:2 模拟录像中，最大画幅高速组合为 **4032×3024、250 fps，单段 60 秒，15,000 帧**。同画幅同帧率下的 6 秒彩色颗粒片平均 302.02 Mbps。3840×2160、250 fps 录满一分钟。1080p60 和 1080p120 各通过两分钟。4032×2268、250 fps 的 6 秒彩色颗粒片平均 309.43 Mbps。全部 118 段共 214,890 帧，2,102 次精确跳转。[逐段数据与失败对照](mac-emulator/examples/movie-422.json) · [录制与复跑](mac-emulator/README.md#录制可播放的-mov)

这 118 段另行统计。Mac 可先暂存下行颜色，也可在交帧时回读原始打包行，再用 libx264 编码，2.12 相机程序封装 MOV、24 位双声道静音与时间码。**下方 R23 试机包未包含这些改动。** 原厂[机内记录为 8-bit 4:2:0，HDMI 为 10-bit 4:2:2](https://app.fujifilm-dsc.com/en/manual/gfx50s-ii/technical_notes/spec/)。真机高速读出、4:2:2 内录、4K 和 800T 视频效果均未验证。

[最早的录像故障定位](docs/MOVIE.md) · [4:2:0 规格实验与约 2660×1496 的窗口估算](docs/MOVIE-LIMITS.md) · [五个开发方向](docs/MOVIE.md#五个开发方向) · [项目交接](PROJECT_HANDOFF.md)

## [下载 R23 RC1 试机包 · 268 KiB](https://github.com/GrauArchive/GFX50SII-800T/releases/download/r23-rc1/GFX50SII-2.12-R23-800T-RC1.zip)

**R23 没有加入 2656×1494 或 10-bit 4:2:2 内录。** 只为验证这项功能时，请勿用该包启动机身。已在 2.12 上正常使用 R23 的机主可以沿用原卡，按 [SD 录像对照说明](docs/SD-VIDEO-CHECK.md)拍摄 1080/29.97P 的 STD 与 8T 原片。Mac 对照工具单独运行，无需更新卡上文件。

[安装与风险](docs/INSTALL.md) · [版本说明](https://github.com/GrauArchive/GFX50SII-800T/releases/tag/r23-rc1) · [Mac 模拟器](mac-emulator/README.md)

只要机身是 **GFX50S II，原厂固件 2.12**，就可以从同一份试机包开始。无需安装旧版，不需要另外下载富士 DAT、运行 Python 或编译模拟器。

> **非官方试用版。** R23 的电脑验证已完成，真机试拍结果待确认。曾有开发版出现卡死和半按快门报错。试用可能丢片、改变设置或导致无法开机，取卡后也不保证恢复。请先备份，用另一张空卡。[安装与风险](docs/INSTALL.md)

1. 点击上方下载链接，或从 [Releases](https://github.com/GrauArchive/GFX50SII-800T/releases/tag/r23-rc1) 的 Assets 里下载 **`GFX50SII-2.12-R23-800T-RC1.zip`**。第一次用和从旧版升级都选它。
2. 在电脑上解压，只把 **`FFINIT.BIN`、`FFBOOT.BIN`、`FFMOD.CFG`** 复制到 SD 卡最外层，与 `DCIM` 同级。不要混放旧文件。
3. 安全弹出，按[启动与首次试拍说明](docs/INSTALL.md)操作。不要进入机身固件升级界面。

请跳过 GitHub 自动提供的 `Source code` 和绿色 `Code → Download ZIP`。如果只有源码，没有上面指定的试机包，请等附件就绪。[查看这次发布的附件和校验值](RELEASE.md)

## 在相机里能做什么

- **胶片模拟共 22 种。** 保留原来的 19 种，增加 REALA ACE、FORTE CHROME、CineStill 800T。三个独立选项，8T 不占用 Fc。菜单中部分项目仍分组显示。800T 是算法风格预设，尚未用实体胶片标定。
- **光晕只给 800T。** 选中 CineStill 800T 后，到「拍摄设置 → 第 2 页 → 800T 红色光晕」选关、弱、中或强。每次开机默认关。目标为单张、L 4∶3、8256 × 6192 的 JPEG 主图。取景器里不会实时出现红晕。
- **四项取景设置。** 在「设置 → 屏幕设置」末页调整 OSD 叠加、构图辅助线、宽幅遮幅和透明 HUD。构图线与遮幅默认关闭。透明 HUD 淡化部分原厂灰色底栏，白色文字和图标仍保留。遮幅用于构图，不裁切照片。本版没有斑马线。
- **Mac 全机模拟器。** 基于 [FujiMod](https://github.com/justjake/fujimod) 的四核 XP4 仿真，包含机型适配、构建工具、按键脚本与截图输出。当前提供命令行源码版。仿真从预装应用开始，不能据此判断真机能否从卡启动。

## 怎么看强档的变化

把相机固定在同一个位置，找一块周围有暗墙的白字灯牌。固定白平衡、曝光和焦点，拍 **强 → 关 → 强**。看原尺寸 JPEG 里字的边缘，再看边缘外侧的暗墙。灯太暗、太小、反差太低，或一片密集灯光超出计算预算时，局部可能看不出变化。

同一张夜景输入在电脑上回放时，白色灯箱外侧达到同一红色阈值的最远一段，从 R22 强档的 40 像素延伸到 R23 的 80 像素。这是一个场景的测量结果，不能推算所有实拍的半径。[完整方法和五处对照](r23/CHANGELOG.md) · [测试范围](docs/TESTING.md)

## 想在电脑上试

| 想做的事 | 需要准备的东西 |
| --- | --- |
| [看原厂中文菜单](mac-emulator/README.md) | Apple Silicon Mac、开发工具和自备的原厂 2.12 DAT |
| [模拟器录制 1080p MOV，含 60 和 120 fps](docs/MOVIE.md) | 新版 Mac 模拟器、原厂 2.12 DAT 和 FFmpeg，可选 R23。高速档仅限模拟器 |
| [看 8T 选项与光晕开关](mac-emulator/README.md#r23) | 同上，另加下载的 R23 RC1 试机 ZIP |
| [测光晕算法](r23/README.md) | 独立合成测试，无需固件或相机 |
| [从旧包复核发布文件](r23/README.md) | 仅此可选开发工具需要指定的 R19S、R20、R21 或 R22 |

下面是源码的可选测试。使用 Python 3.9 或更新版本，在仓库根目录运行。

```sh
python3 -IB r23/tests/test_update.py
python3 -IB xlab/tests/test_hfr.py
```

测试不接设备、不下载固件。试拍遇到问题，可按[反馈模板](.github/ISSUE_TEMPLATE/feedback.md)提供版本、设置和症状。请勿上传原始固件、机身备份、内存快照或含个人信息的照片。

[安装与退出](docs/INSTALL.md) · [Mac 仿真器](mac-emulator/README.md) · [证据与限制](docs/TESTING.md) · [来源与许可](NOTICE.md) · [R23 发布说明](RELEASE.md)
