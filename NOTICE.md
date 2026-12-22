# 来源、许可和分发范围

## FujiMod

Mac 仿真器基于 [justjake/fujimod](https://github.com/justjake/fujimod) 的 [093d2588 版本](https://github.com/justjake/fujimod/tree/093d258828ea5d9e388f7f08c9e5d95a998b2b00)。原项目提供相机仿真框架、处理器后端和硬件模型。本项目提供 GFX50S II 2.12 的适配和复现脚本。与上游开发者没有官方合作关系。

2026 年 12 月 18 日整理了[源代码差异](mac-emulator/patches/gfx50s2-212.patch)。其中 13 个 Rust 文件涉及控制输入、设备响应、XP4 图像路径与时序等，另有 5 个机型、按键和启动配置文件。上游提交、子模块版本与修改后摘要见 [pin.json](mac-emulator/pin.json)。请保留上游作者署名、版权说明、修改记录和[GNU GPL 第 2 版](mac-emulator/LICENSE)。FujiMod 及其派生适配代码沿用 GPL-2.0-only。各依赖遵循各自许可。

2026 年 12 月 21 至 22 日新增录像时序、图像传输、连续启停与色度验证，当前补丁共涉及 30 个文件。主机编码实验的独立 C 进程在运行时通过本机 `pkg-config` 查找 [VideoLAN x264](https://www.videolan.org/developers/x264.html)。仓库不附带 x264 库文件或编译产物。旧对照使用上游依赖 OpenH264。

2026 年 12 月 22 日新增[模拟 ARM 录像编码源文件](mac-emulator/arm422.c)和[调用入口](mac-emulator/arm422_entry.S)，由本机 Clang 临时编译。此模式下相机模拟器中的 ARM 核运行独立的固定尺寸帧内编码程序，不调用 x264 或 OpenH264。仓库仅收录实现、验证程序和实测摘要。未发布相机升级镜像。技术范围和验证方式见[开发日记](docs/VIDEO-DEVELOPMENT.md#十四把编码移到模拟相机的-arm-核上)。

## 相机与风格名称

富士、GFX、REALA ACE、CineStill 等名称仅用于描述机型、兼容性或风格。该实验未经相机或胶片厂商认证。800T 光晕的视觉参考包括 Lomography 社区的[夜间路口](https://www.lomography.com/films/871964831-cinestill-800t/photos/29089377?order=selected)与[高松咖啡店](https://www.lomography.com/films/871964831-cinestill-800t/photos/28358159?order=selected)。这些照片未收录在仓库中，冲洗和扫描也会影响它们的观感。

[富士 GFX50S II 固件页面及许可协议](https://www.fujifilm-x.com/global/support/download/firmware/cameras/gfx50s-ii/)第 3 条对逆向、反编译和反汇编等行为设有限制。请在获取、处理或分发相关材料前自行确认权利范围。拥有机身或能够下载 DAT 不代表获得上述许可。本项目不代表厂商授予任何固件、图标、色彩资源或基础包的使用权。

## SD 试机附件与源码的区别

- 试机 ZIP 是独立的 Release 附件。`FFINIT.BIN` 含移植的原厂内存初始化代码、参数表和 SD 加载器。`FFBOOT.BIN` 含压缩的启动代码与应用增量，运行时还需机身原有的 2.12 数据。不能把这两件文件概括为仅含自写算法。
- SD 加载器另涉及 [FujiMod 的早期版本](https://github.com/justjake/fujimod/tree/ceeedba2bed2489fcaef7bc3927ed3ede88869a0) 与 [GFX100S 参考项目](https://github.com/xlxsui/gfx100s-firmware)。仓库未提供厂商对相关内容的再分发授权证明。再分发前请核实各组件权利和适用的 [GPL 第 2 版](mac-emulator/LICENSE) 对应源码与署名要求。下述升级工具本身不构成完整引导程序的对应源码。

## 本地 R23 Video V1

[视频应用程序](xlab/video)包括另行编写的菜单、录制状态、ARM 编码及测试。它复用需要使用者自行提供的原 R23 RC1 包和指定 2.12 输入。构建工具只生成本地候选包，不包含加载器的完整源码。Git 中的模拟验收清单只有参数、结果与文件摘要。请勿把本地构建产物、菜单截图、原厂文件或机身资料加入发布附件。

## 本次候选内容

[光晕算法和工具清单](r23/PROVENANCE.md)列出了独立算法、编译片段及更早阶段的参考项目，其中的旧版 FujiMod 引用不用于本次模拟器构建。R23 升级工具只接受指定旧包。除上游及其派生部分适用的既有许可外，本项目尚未为其他独立代码指定新增的开源许可。

源码 ZIP 不包含原厂 DAT、完整 FFINIT/FFBOOT、主板 NOR、个人设置、私有照片、模拟器快照或已编译的 Mac 可执行文件。不要把本地输入、缓存、输出或整份工作目录打包上传。
