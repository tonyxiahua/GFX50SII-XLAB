# GFX50S II · 800T 红色光晕

**R23 RC1　/　原厂固件 2.12　/　非官方实验版**

## xlab-tools · Mac 模拟器视频开发

**[模拟录像规格探索](docs/MOVIE-LIMITS.md)**　在 Mac 模拟器上，3840×2160 64 fps、2560×1440 144 fps、1920×1080 250 fps 分别录满一分钟，得到 3,840、8,640、15,000 帧。另用带动态颗粒的测试图录制 4K 60 fps，五秒视频流平均 237.42 Mbps。每档单独测试，帧率按虚拟时间计算。[复跑命令](mac-emulator/README.md#探索分辨率与帧率) · [逐段验收](mac-emulator/examples/movie-limits.json)

**机身研究建议**　1920×1440 在原 11 位字段下录出 60.06 秒的 4:3 测试图，先核对比例。16:9 方向建议先查 2560×1440 和 2656×1494 的 29.97p 读出。两档同样录出 1,800 帧，但依赖模拟器扩展到 12 位的尺寸字段。处理窗口估算约为 2660×1496，实际前端读出与编码带宽待确认。[富士公布的机内上限](https://www.fujifilm-x.com/global/products/cameras/gfx50s-ii/)为 1920×1080 29.97p、50 Mbps。

**模拟器已能录制可播放的 1080p MOV。** 在原厂 2.12 基线上，60 fps 和 120 fps 各录制了两分钟，分别得到 7,200 帧和 14,400 帧。两段的输入编号逐帧连续，视频、音频和时间码均为 120 秒。

- 恢复视频菜单和 R23 的 8T 选片流程，修复首帧未送达、首帧全绿和静音轨混入图像数据的问题。
- 先按正常时序进入待机，再同步切换预览与录像节拍，增加模拟 CPU 的处理预算。120 fps 现可越过原先停在第 17 至 19 帧的位置，正常停录并封装文件。

输入是移动彩条和静音。Mac 用 OpenH264 编码，模拟器中的相机程序负责封装 MOV。**下方 R23 试机包未包含这些改动。** 真机高速读出、编码能力和 800T 视频效果均未验证。

[录制命令](mac-emulator/README.md#录制-1080p-60-和-120-fps) · [故障定位与修复](docs/MOVIE.md#从-60-到-120-的故障定位) · [20 组验收数据](mac-emulator/examples/hfr-checks.json) · [五个开发方向](docs/MOVIE.md#五个开发方向)

## [下载 R23 RC1 试机包 · 268 KiB](https://github.com/GrauArchive/GFX50SII-800T/releases/download/r23-rc1/GFX50SII-2.12-R23-800T-RC1.zip)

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
