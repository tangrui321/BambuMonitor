## v3.18.0 · 原生界面完整重做：Studio 卡片布局 + 全控件实测 + 33–41MB 播放内存

- 修复 v3.16.0 原生窗口按钮被背景覆盖的问题（父窗口未设置 `WS_CLIPCHILDREN` 且直接用 `GetDC` 刷屏），改为标准 `WM_PAINT`/`EndPaint` 双缓冲 + `BS_OWNERDRAW` 原生按钮 + 独立视频子窗口绘制。
- 完整界面：Studio 浅色卡片风格（可切深色），左栏打印机列表，右侧当前打印/温度/AMS 卡片，视频右侧叠显进度/喷嘴/热床 HUD，左下角绿色圆形播放/暂停键（图标互斥、暂停保留末帧），舱内/俯视切换、重连、PNG 截图、全屏（F11/Esc，播放键不挡标题）、原生「接入打印机」对话框。
- 实测：单文件 **1,766,400 B（已配置）/ 1,765,376 B（无凭据）**，播放内存 **约 33–41 MB**，**0 个 Edge 进程**；53 项 Python 测试通过。

# Bambu 监控台 · 官方 Studio 风格现代控制台（v3.18.0）

> 纯局域网 Bambu Lab H3C 打印舱监控台。**只保留现代控制台**：`/` 直接打开现代界面，`/modern` 保留为兼容别名；旧 F101/绿黑监控台及 `/classic`、`/telemetry` 原始数据页已从界面与发布包删除。

![现代控制台首页 · 点击播放后的信息叠加（离线DEMO合成画面）](web/screenshots/modern-studio.png)

> 截图为 `--demo` 点击播放后的合成相机画面与模拟 H3C 状态，有 DEMO 标识。v3.8 起打开页面默认不自动播放，左下角固定一个玻璃圆形播放键；点击后同一按键变为暂停图标才开始拉流，并在视频右侧叠加实时进度、喷嘴与热床温度。真实设备实机画面/温度/AMS 已验证可读。

## v3.18.0 · Edge 访客模式：不再弹微软账号同步弹窗 / 消除打开时等待

- 用户截图显示打开 exe 后弹出 Microsoft Edge「我们现在正在在你的所有设备上同步你的浏览数据 / 登录 Microsoft Edge」模态框，挡住监控台并让人觉得「鼠标转圈圈、不秒开」。这是对系统 Edge 使用默认 User Data + 新建 profile-directory 时触发的 Edge 账号/同步首次弹窗。
- 修复：Rust launch_window 改用系统 Edge/Chrome 的访客模式（--guest）打开 --app 窗口，并附加 --disable-sync --disable-fre --disable-first-run-ui --disable-features=SigninInterceptFirstRunExperience,SigninIntercept,EdgeSyncPromo,msEdgeSyncPromo。访客模式不登录微软账号、不弹同步向导、不创建持久浏览器 profile/localStorage；打印机配置仍保存在 Rust 自己的 configured/clean 档案目录，隔离性更强。
- 同时在 Win32 主线程启动时调用 PeekMessageW(PM_NOREMOVE) 立即标记输入空闲，让资源管理器更快清除双击后的等待光标（实测 WaitForInputIdle 约 63 ms、API 约 79 ms；Defender 扫描约 68 ms，无 Zone.Identifier）。
- 实测 v3.18.0 真实打开：Edge 命令行确认含 --guest 且无账号弹窗，桌面截图显示 Bambu Deck 主界面直接可见（3DP-32X-699 · 100% · 22°C/21°C · AMS 3H），无红条、无浏览器阻塞弹窗。窗口标题带「[访客]」属正常。代价：浏览器侧 localStorage（如主题选择）不跨重启保存，程序配置/打印机/访问码不受影响。
- 已配置 exe 1,527,808 B（SHA-256 651fdf644e0fc1efd8c2cc7b8efef563f38ebddf6766db718afbb29e9dd6c999），无凭据 exe 1,527,296 B（04cdcf38b9a0e7632187b1ee8046041c7b01d7bb4ebdc228ed80e5eb3790a211）；保留 v3.15.1 的切换/立即 200 响应头修复与 53 项测试通过。

## v3.18.0 · 纯 Rust 原生界面 + 开源 OpenH264：彻底不打开 Edge，内存降到约 45–50 MB

- 用户确认用开源替代实现 Rust 原生界面。本版默认不再打开系统 Edge/Chrome，而是直接创建 **Win32 原生窗口**（`rust/src/native_ui.rs`）并用开源 **Cisco OpenH264**（`rust/src/codec.rs`）在 Rust 内解码打印机原始 H.264 流。
- **实测**：单文件 **1,667,072 B（已配置）/ 1,666,560 B（无凭据）**；空闲内存 **约 22 MB**，实时解码播放时 **约 45.5–47.9 MB**（对比 Edge 方案 200+ MB）；Edge 进程数打开前后不变（0 新增）。
- 原生界面功能：播放/暂停（保留末帧）、舱内/俯视双镜头切换（实测 1680×1080 与 1632×1224 均正确切换）、截图（BMP）、右侧进度/喷嘴/热床/状态/当前镜头 HUD、无凭据版原生输入框添加打印机（实测添加后自动 MQTT 连接并播放）、关闭窗口驻留托盘、单击托盘打开、右键退出。
- **许可合规**：OpenH264 DLL **不打包进 exe 或压缩包**。首次点击播放时从 Cisco 官方服务器下载（约 0.6MB 压缩包），校验官方 SHA-256 后缓存到 %LOCALAPPDATA%\BambuDeckMonitor\openh264\，之后离线可用。
- 兼容选项：--web-ui 可回到系统 Edge 访客模式 Web 界面。53 项 Python 自动化测试通过。

## v3.15.1 · 修复视频切换报错与打开时转圈

- 用户反馈「视频切换还有问题、报错，打开时转圈圈不是秒开吗」。根因与修复：
  1. 切换报错：前端发送 {camera:"chamber"|"birdseye"}，Rust 只从 camera_key 解析字符串，漏掉了 camera 字段，导致「缺少 camera_id」；同时切换确认分支里 if let Some(target) = *ps2.switch_target.lock().await 的临时 MutexGuard 在分支体内仍被持有，再次 lock() 造成死锁，打印机其实已切换但状态卡住。已改为先复制 target 值再释放锁，并同时解析 camera/camera_key/camera_id 字符串与整数；切换前释放旧 RTSPS 会话，切换确认后自动重连。
  2. 打开时转圈圈：Rust /api/camera/native 过去先等 RTSPS 握手和首帧 IDR 才返回 HTTP 200，浏览器标签页一直显示加载转圈。现在立即返回 200 + 响应头（X-Bambu-Video-Codec: avc1.641029、browser-webcodecs-annexb），在流式响应体内再连接 RTSPS 并等首帧；浏览器显示应用内「正在连接」状态而非标签页转圈，客户端断开时释放相机（ViewerGuard Drop）。
  3. 同步对齐 MQTT 客户端：消费命令前先完整读完一个 MQTT 报文，避免 tokio::time::timeout / select! 在报文读到一半时取消导致 TLS 流损坏；客户端 ID 与启动顺序对齐 Python 版。
- 实测：切换 4→5 与 5→4 均 1.2–2.0 秒确认，切换后 /api/camera/native 立即 200（0–14 ms 响应头）并出首包关键帧；WebCodecs 播放与暂停末帧无 JS 异常；托盘单击打开、关窗驻留、右键退出不变。已配置 exe 1,528,832 B、无凭据 exe 1,528,320 B；53 项 Python 自动化测试通过。

## v3.15.0 · Rust 重写：1.5 MB 单文件，无 Python 运行时 / 无 C# 缓存启动器

- 按用户确认的**方案 1** 用 Rust 重写后端，保留现有 Web UI（`index.html / app.js / app.css`）与系统 Edge/Chrome 的 WebCodecs 解码：
  - 单文件 exe 从 v3.18.0 的 10.4 MB 降到 **1.52 MB**（已配置 1,522,176 B、无凭据 1,521,152 B），PE subsystem=2 无控制台；不再有 Python 运行时、PyInstaller onedir 缓存目录、C# 启动器、pystray/Pillow。
  - 后端模块：`rust/src/rtsp.rs`（RTSPS Digest + SDP + RTP-TCP interleaved + STAP-A/FU-A + AnnexB）、`mqtt.rs`（MQTT 3.1.1/TLS 直连、pushall、QoS1 相机命令）、`status.rs`（完整状态归一化）、`state.rs`（HTTP 状态与控制）、`http.rs`（axum 静态嵌入与 API）、`tray.rs`（Win32 原生托盘，单击打开/右键退出）、`config.rs`（v3 配置与 configured/clean 档案隔离）。
  - 实测：clean 版 API **65 ms**、configured 版 API **22 ms**、可见窗口 **582 ms**（Edge 侧仍占主要时间）；真实相机 WebCodecs 播放 1680×1080 canvas、HUD 100%·23°C/22°C、暂停保留末帧、无 JS 异常；原生 `/api/camera/native` 200 / avc1.641029 / 首包关键帧；MQTT 8 秒内持续 9 条状态上报；托盘单击打开、关窗驻留、右键退出、clean/configured 隔离全部通过。
  - 范围：精简版仅原始 H.264 直通，不含 MJPEG/HLS/RTMP/SRT 推流/FFmpeg；不内置浏览器/播放器；启动动画已移除；默认关窗驻留托盘、`--exit-on-close` 完全退出；`--isolated-browser` 使用独立 user-data-dir。
  - 构建：`python windows/build_rust.py`（Rust 1.101 + cargo；Windows 需 MinGW binutils 提供 dlltool/as，脚本自动使用本机 ANSYS MinGW 路径）。旧 Python 后端仍保留在源码中供 NAS/Docker 使用；53 项 Python 自动化测试仍通过。

## v3.14.2 · 托盘改为单击打开窗口

- 用户问“为什么托盘要双击才能打开窗口”。此前原生托盘沿用了 Windows 通知区域惯例（WM_LBUTTONDBLCLK 双击打开、右键菜单）；现在改为**单击托盘图标即打开监控台窗口**（同时保留双击兼容），右键仍弹出「打开监控台 / 查看运行日志 / 退出 BambuMonitor」。日志更新为「单击托盘图标打开监控台；右键可查看日志或退出」。
- 实测：发送托盘左键单击消息后可见窗口从 0 变 1（单窗口、无重复），关闭窗口后托盘仍驻留，右键退出后进程与窗口归零。
- 其余不变：默认关窗驻留托盘、`--exit-on-close` 完全退出、约 10 MB 单文件、8 KB C# 缓存启动器、原生 Win32 托盘、无动画、configured/clean 隔离、系统 Edge 独立 profile 秒开、纯 Python RTSPS + WebCodecs。已配置 exe 10,399,697 B（SHA-256 46497e660839efca2ecf9bea374f76e3fdbbfdc2991a82ac7187218373f4480c），无凭据 exe 10,399,428 B（SHA-256 62d638c6011cef7a5f7cde6703a9015ec0f59403b571bac86bff206deb023a49）；53 项自动化测试通过。

## v3.14.1 · 改回默认「关窗驻留托盘、右键退出」

- 用户要求把默认行为改回关窗后留在右下角托盘。v3.18.0 起：**关闭监控台窗口 → 释放相机与浏览器窗口，但 BambuMonitorApp 进程与原生 Win32 托盘图标继续驻留**；双击托盘图标或右键「打开监控台」可重新打开窗口；**右键「退出 BambuMonitor」才彻底结束服务、相机与托盘**。
- 需要完全“关窗即退出”时，启动加 `--exit-on-close`（v3.12.2–v3.14.0 的旧默认）；旧 `--keep-tray` 参数保留为兼容空操作。实测：默认启动关窗后 API 仍可用、托盘 1、窗口 0、BambuMonitorApp 进程 1，右键托盘退出后全部归零；加 `--exit-on-close` 后关窗直接归零。
- 8 KB C# 缓存启动器、原生托盘（无 pystray/Pillow）、约 10 MB 单文件、无动画、configured/clean 隔离、系统 Edge 独立 profile、纯 Python RTSPS + WebCodecs 均不变；53 项自动化测试通过。已配置 exe 10,400,060 B（SHA-256 7f5d99702af870c3f55a57c6e3559d1639249ab076ef25d1f31752a3b50e21b0），无凭据 exe 10,399,791 B（SHA-256 f5e6428823bb29fda4a50c26cced9d6d8009bb7533da33cc92a4ab4bb506ff02）。

## v3.14.0 · 1+2 优化：8 KB 原生启动器 + 缓存 onedir + 原生 Win32 托盘

- **单文件不再每次自解压**：用系统自带 .NET C# 编译器编译一个 **8,192 字节** 的无窗口原生启动器（windows/launcher/launcher.cs），把 PyInstaller --onedir 完整运行时（BambuMonitorApp.exe + _internal，23.6 MB/52 文件）压缩为 9.9 MB 追加在 exe 末尾。首次启动按 SHA-256 校验并解压到 %LOCALAPPDATA%\BambuDeckMonitor\<configured|clean>\runtime\<hash>\，写入 .ready；之后每次双击**跳过自解压**，直接启动缓存的 onedir 程序。单文件仍是一个 exe，PE subsystem=2 无控制台。
- **移除 pystray + Pillow**：bambu_deck/server.py 改为 ctypes 直接调用 Win32 Shell_NotifyIconW + 隐藏消息窗口 + CreatePopupMenu，实现绿色托盘图标、双击打开监控台、右键「打开监控台 / 查看运行日志 / 退出 BambuMonitor」。启动器与运行时都不再包含 pystray/Pillow/tkinter；实测原生托盘出现且右键「退出 BambuMonitor」可正常关闭服务。
- **体积与速度**：单文件从 16.86 MB 降到 **10,400,891 字节（约 9.9 MiB）**；实测无凭据 exe 冷启动（含首次展开缓存）API 388 ms / 可见窗口 **677 ms**，热启动 API 334 ms / 可见窗口 **417 ms**（上一版 v3.13.3 冷 881 ms / 热 610 ms）。关闭窗口/右键托盘退出仍归零进程，configured/clean 配置档案与 Edge profile 隔离不变，纯 Python RTSPS + WebCodecs 原生相机实测 200 / avc1.641029 / 首包关键帧正常；53 项自动化测试通过。
- **构建**：python windows/build_cached.py（自动编译 C# 启动器 → 生成 onedir 运行时 → 产出两个 --cached 单文件 exe）。已配置 exe 10,400,891 B（SHA-256 2f0ce9b4c77baa1f180928349ae7e4e59c5742c37fc05d37ebd4c7725d1f51ca），无凭据 exe 10,400,622 B（SHA-256 051bba3a4971371ce0f518f4a1985ab3ea4798d4933a353c6d3676162977b0ca）。缓存目录按 payload SHA-256 命名，升级自动展开到新目录；首次展开会多占约 23.6 MB 本地磁盘，可安全清理旧 hash 目录。

## v3.13.3 · 移除启动动画，直接打开主界面

- 用户明确要求“不要这个启动动画没用”。已彻底移除启动卡片（HTML/CSS/JS 与截图全部删除），页面加载后直接显示主控制台，不再人为增加 1.1 秒等待。
- 启动路径已做过的优化全部保留：socket 绑定后立刻打开窗口（无 0.6 秒固定延迟）、托盘并行初始化、默认复用已运行的系统 Edge/Chrome 进程 + 独立 profile-directory。实测 v3.18.0 无凭据 exe：冷启动 API 449 ms / 可见窗口 881 ms；热启动 API 363 ms / 可见窗口 610 ms；HTML 不含任何启动动画元素。
- 若双击后仍感到“几秒”：通常是 Windows Defender/SmartScreen 首次扫描 16 MB exe、或系统 Edge 全部关闭后的首次浏览器冷启动、或旧版进程占用端口导致单实例检测等待。可先结束残留 BambuMonitor/旧 Edge 窗口再打开；日志位于 %LOCALAPPDATA%\BambuDeckMonitor\configured 或 clean 目录，含首次展开耗时。
- 基础 exe 16,858,872 B（SHA-256 8ecf8b9cb569a941d35eb72c7406ed5683b9f68c3ae1b0644ad840b9f0f7a6c0）；已配置极简 exe 16,859,345 B（254cf5e6b44c146ab15b773ba893560e2346d4aec5320de9afb124cf01c01623）；无凭据极简 exe 16,859,073 B（86c1f9f81af89b92fc800a2243b04948e80c8e7a65144506782d9bdeb09831d2）。53 项自动化测试通过。

## v3.13.0 · 秒开：复用系统 Edge/Chrome 进程 + 独立 profile 隔离

- 用户反馈启动仍不够快。测量 v3.12.2：单个 exe 从启动到 API 就绪约 0.8–0.9 s、独立 `--user-data-dir` 的 Edge 应用窗口约 0.8–1.3 s；窗口固定 0.6 s 延迟已去掉，但现在把启动再压到 **0.3–0.9 s 看到窗口**。
- **默认复用已在运行的系统 Edge/Chrome**：单文件版启动窗口时用系统浏览器默认用户数据目录，但加 **独立 `--profile-directory=BambuDeckMonitor_Configured` / `BambuDeckMonitor_Clean`**，而不是共享 Default 或本机已保存配置。两者 localStorage、cookie、缓存完全隔离，也不与你的日常浏览器配置混用；已配置版和无凭据版仍各自独立。若 Edge/Chrome 已经在运行，新窗口直接由现有浏览器进程打开，几乎无冷启动开销；若尚未运行，则首次仍会启动浏览器（约 1 s 级，后续秒开）。
- **不依赖“浏览器进程是否退出”来判断关窗**：v3.12.2 靠跟踪独立浏览器 Popen 判断关窗，复用系统浏览器进程后 Popen 会立即交还，不能用。v3.18.0 改为前端页面心跳 + 关闭信标：`/api/window-heartbeat` 每 2 s 上报一次，`beforeunload`/`pagehide` 发 `/api/window-close`；后台 6 s 收不到心跳或收到关闭信标后约 0.55 s 即结束服务/相机/托盘。因此**复用系统浏览器仍满足“关闭窗口即完全退出”**，托盘右键「退出 BambuMonitor」也保留。`--keep-tray` 可恢复旧驻留托盘行为。
- **可选完全隔离浏览器目录**：不想在 Edge/Chrome 用户数据目录里新增两个 BambuDeckMonitor profile 时，用 `--isolated-browser` 启动，退回 v3.12.2 的独立 `--user-data-dir` 模式（启动稍慢，但不接触系统日常 profile）。`--no-browser` / `--no-window` 仍驻留托盘、右键退出。
- **实测（2026-12-26）**：复用已运行的 Edge 默认用户数据目录 + 独立 profile-directory：无凭据版 `/api/health` v3.18.0 profile=clean、printers=0，可见窗口 **327–610 ms**；已配置版 profile=configured、printers=1、Edge 参数确认 `--profile-directory=BambuDeckMonitor_Configured`，可见窗口约 862 ms；真实 Win32 关闭窗口信标后 API 不可达、BambuMonitor 进程数 0、窗口数 0，日志写“监控台窗口已关闭，程序退出”。基础 exe 16,859,453 B，SHA-256 `c8d7a7e70692f313000376044292ca84f3ab51b4fce06159280990d956478f83`；极简已配置 exe 16,859,926 B（`f344adeb1fbc38bfad08068529e09e184175d02b4a8b9df481e10e3fcea96029`）、无凭据 exe 16,859,654 B（`ced2fab0a22199152596671a00bb5c590f7878a10a9366af0c531da4aa097644`）。53 项自动化测试通过。

## v3.12.2 · 修复关闭窗口后仍在后台运行：关闭最后一个窗口即退出

- 用户反馈关闭监控台窗口后程序仍在后台运行。v3.12.0/1 的单文件版把“关闭窗口即最小化到托盘”作为默认行为，仅右键托盘才真正退出；这不符合现在“关闭窗口就结束”的预期。
- **新默认**：极简单文件版（及所有带独立浏览器 profile 的单文件版）关闭最后一个监控台应用窗口 → 浏览器进程退出 → 后台监视器在约 1.2 秒内结束 HTTP 服务、相机/FFmpeg 线程、MQTT 与托盘图标，进程完全退出，不再驻留后台。实现：launch_window 返回浏览器 Popen 并登记；只有当使用了独立 browser-profile（单文件版自动设置）时才监视；窗口全部关闭后调用 server.shutdown。混用系统已有 Edge/Chrome 主进程时不会误判（本版使用独立 --user-data-dir）。
- **右键托盘仍可退出**：窗口打开期间，右下角绿色托盘图标仍存在，右键仍有「打开监控台 / 查看运行日志 / 退出 BambuMonitor」；只是关闭窗口现在也会直接退出。**想保留旧行为**（关闭窗口后驻留托盘、靠右键退出），请加 `--keep-tray` 启动。`--no-browser` 或 `--no-window`（借用系统默认浏览器普通标签）没有可跟踪的独立应用窗口，程序会留在托盘，右键退出或任务管理器结束。
- **实测**：v3.18.0 无凭据极简 exe 启动后系统 Edge 打开 `--app=http://127.0.0.1:8804/`（独立 profile），API 正常、health profile=clean、printers=0；关闭该包全部 Edge 进程（等同关闭窗口）后：API 不可达、BambuMonitor 进程数 0，日志记录“监控台窗口已关闭，程序退出”。带 `--keep-tray` 同样操作后 API 仍可用、2 个 BambuMonitor 进程仍在（旧驻留行为）。此前 v3.12.1 的 configured/clean 档案隔离修复保留。
- **新校验值（v3.18.0）**：已配置 exe 16,858,868 字节，SHA-256 `36c176f9d04a46cabe4465a56d9d53a0f6b7e2a556efca71ef7f717e54428593`；无凭据 exe 16,858,596 字节，SHA-256 `3ad8b1ef41173b4d7cbe7df2902a1c773a2374080602b4b3861525e1d90279cd`。基础 exe 16,858,395 B，SHA-256 `a991b3236246ce63197f1de3c9609be525651e775ee7005c74d87c870216f33f`。旧 v3.12.1 无此修复，请使用 v3.18.0；53 项自动化测试通过。

## v3.12.1 · 修复“无凭据版仍能打开我的打印机”：配置档案隔离

- 用户反馈无凭据 exe 也能直接打开他的打印机。原因不是 exe 含访问码，而是 v3.12.0 的已配置版与无凭据版共用同一个用户配置位置 `%LOCALAPPDATA%\BambuDeckMonitor\config.json`：先运行过“本机已配置”版会把真实局域网配置写到那里，随后“无凭据”版启动时沿用了这份本机已保存配置（同一 Windows 账号/同一台机器上才会发生；拿到干净电脑/新 Windows 用户上仍是 printers=0）。旧版浏览器默认 profile 也共享 localStorage，单实例检查也未区分版本。
- **修复**：单文件 exe 的 payload 里有/没有内嵌 config.json 决定 profile：已配置版使用 `%LOCALAPPDATA%\BambuDeckMonitor\configured\`，无凭据版使用 `...\clean\`；两者的 config.json、日志、runtime 缓存、浏览器 user-data-dir（browser-profile）完全分开。`/api/health` 增加 profile；单实例检测仅在 profile 一致时复用现有实例，不会让 clean exe 打开 configured 实例的界面。新版本不再读取旧共享根位置的 `%LOCALAPPDATA%\BambuDeckMonitor\config.json`。已配置版首次从内嵌配置种子到 configured/；clean 永久从空配置开始，直到用户自己添加打印机。
- **实测**：在隔离测试 LOCALAPPDATA 中预先放一份旧共享根 config.json（模拟用户已先跑过旧版/已配置版）：config v3.18.0 exe 启动，/api/health profile=configured、printers=1、connected=true、FINISHED；随后关闭并用同一 LOCALAPPDATA 启动无凭据 v3.18.0 exe：/api/health profile=clean、printers=0、clean/config.json 不存在（旧根 config 仍在但被忽略）。因此“无凭据”现在在同一台电脑上也不会继承已配置版的访问码/打印机。
- **新校验值**：已配置 exe 16,856,693 字节，SHA-256 `db9ddbe6be22518c31c1b1cb719dc386a868f24064df36355c7a25a65e385cbb`；无凭据 exe 16,856,421 字节，SHA-256 `34a392c1758949bf44f7a6847f4607349012f9a953c6ff9026b115f32e8b5f40`。基础 exe 16,856,220 B，SHA-256 `dac496178d1d57a644328213d142c5d340bf246ccefcddd121a1e7e49a855cf6`。旧 v3.12.0 极简 exe 不再保留在归档；请使用 v3.18.0。53 项自动化测试通过。
- 说明：极简版的其他设计与限制不变（不内置 Chromium/FFmpeg；纯 Python RTSPS + 系统 Edge WebCodecs；只支持原始 H.264 直通，不含 MJPEG/HLS/推流）。v3.11.0 旧全依赖/精简版为历史备用，仍沿用旧的共享配置位置（若混用其无凭据版也需清理旧根配置或仅用已配置版）。

## v3.12.0 · 极简单文件 exe（约 16 MB）：不打包浏览器、不打包 FFmpeg/播放器

- 用户要求不要塞完整浏览器和播放器、尽量精简，可用开源替代。新增 **极简单文件 exe**：不内置 Chromium、不内置 FFmpeg；只用 Python 标准库实现约 16 KB 的 RTSPS Digest 客户端 + H.264 RTP 解包器（bambu_deck/rtsp_live.py，开源可审），把原始 H.264 AnnexB 通过本地 HTTP 送给系统浏览器；H.264 解码由 Windows 自带 Edge/Chrome 的 **WebCodecs** 原生完成并画到 canvas（Chromium 是开源内核）。不携带完整播放器，不引入第三方 Python 依赖。
- **体积**：本机已配置 **16,858,266 字节（约 16.1 MiB / 16.9 MB）**，无凭据 **16,857,994 字节**。相比全依赖单文件 247 MiB 缩小约 15 倍；只比基础 Python/托盘 exe 大不到 1 KB（内嵌配置+lean 标记）。仍为无窗口托盘程序：关闭窗口后驻留右下角，右键可「打开监控台/查看运行日志/退出 BambuMonitor」。
- **极限精简的取舍**：需要本机有 Windows 10/11 自带 Edge（或已装 Chrome）来显示界面并用 WebCodecs 解码；极简版只支持原始 H.264 直通，兼容 MJPEG / HLS / RTMP/SRT 推流不可用（无 FFmpeg；界面禁用/提示）。要完全不依赖任何本机应用或需要 MJPEG/HLS，继续用 v3.11.0 的全依赖（247 MiB）或 45 MiB 精简单文件（见归档）。
- **启动方式**：单文件 exe 首次启动把 lean.flag + 可选 config 写入 %LOCALAPPDATA%\BambuDeckMonitor\runtime\<hash>，设置 BAMBU_DISABLE_FFMPEG=1 强制原生链路（不探测本机 FFmpeg/BambuStudio），用系统 Edge/Chrome 打开应用窗口。无 FFmpeg 时 JS 自动切换到原生 WebCodecs 路径，兼容模式按钮提示不可用。
- **实测（2026-12-26）**：配置版极简 exe（只有一个文件放空目录）启动：版本 3.18.0、connected=true、media.ffmpeg=false/libx264=false/native_video=true；日志“极简模式 · Python 原生 RTSPS + 浏览器 WebCodecs 本机解码”。用系统 Edge 打开页面点击播放：帧经 WebCodecs 绘制到 1632×1224 canvas（非 video/img）、持续更新（5 秒后仍 live、采样像素非黑）、HUD 100%·34°C/41°C、无 JS 异常；暂停保留 1632×1224 末帧并释放 native 流。纯 Python 客户端抓包校验原始 H.264 1632×1224@30fps；/api/camera/native 响应头 X-Bambu-Video-Mode=browser-webcodecs-annexb、X-Bambu-Video-Codec=avc1.641029，首包关键帧后续 delta；未向打印机发送运动/温控/任务/AMS 写入。
- **测试**：全部 53 项自动化测试通过（本次新增/修改后）；基础 exe 16,857,793 B，SHA-256 6a78d6c5efb5e94c2b604b9bf54185449e117592344067ac91cc796c12cc01ff；极简单文件校验值见归档。

## v3.11.0 · Windows 单文件 exe：一个文件全搞定 + 两种体积

- 用户要求把全依赖包精简成一个 exe。现在将 `browser/`、`runtime/ffmpeg.exe`（私有版另含 config.json）压缩成内嵌 ZIP 追加到无窗口托盘 exe 末尾，带 64 字节 footer（magic/offset/length/SHA-256），**交付只有一个 BambuMonitor.exe 文件**，双击即用、无命令行黑框。
- **首次运行**：校验 SHA-256 后解压到 `%LOCALAPPDATA%\BambuDeckMonitor\runtime\<hash>\`（实测约 2 秒，之后复用不重复解压，升级后新 hash 目录）；单文件版 config/log 固定在 `%LOCALAPPDATA%\BambuDeckMonitor\`（私有版首次从内嵌配置复制，已有配置不覆盖）。托盘行为不变：关闭监控台窗口后服务留在右下角托盘，右键托盘图标可打开监控台/查看日志/**退出 BambuMonitor**；退出即停服务、相机与托盘。再次双击 exe 会复用已有实例。
- **体积精简 1：全依赖单文件约 247 MB**：去除全依赖文件夹 ZIP 中重复的 exe/说明，并裁剪 Chrome 的 `setup.exe`/更新/诊断/PWA 辅助 exe 及非必要语言包（保留 zh-CN/zh-TW/en-US/en-GB）——本机已配置 **259,246,342 字节**、无凭据 **259,246,070 字节**；比 285 MB 的文件夹 zip 小约 26 MB，仍内置完整 Chromium 内核与 FFmpeg。仅 chrome.dll 压缩后就约 152 MB，这是在仍内置浏览器时无法大幅再缩的下限。
- **体积精简 2：精简单文件约 45 MB**（内嵌 FFmpeg + 托盘应用，不带 Chromium，界面借用 Windows 10/11 自带 Edge/Chrome）：本机已配置 **47,416,590 字节**、无凭据 **47,416,318 字节**。不需要 Python/Docker/Bambu Studio/系统 FFmpeg，但需要本机有 Edge（或 Chrome）；不是“零外部依赖”版。
- **实测（2026-12-26）**：仅把 259,246,342 字节的配置版 exe 放到空文件夹启动：首次约 2 秒解压组件、约 6 秒 API 就绪，版本 3.18.0、connected=true、RUNNING；浏览器实际进程路径 `%LOCALAPPDATA%\BambuDeckMonitor\runtime\<hash>\browser\chrome.exe --app=http://127.0.0.1:8796/`，托盘日志显示已启动；裁剪后的 Chromium 159 无头打开界面点击播放：原始直通 1632×1224、readyState4、currentTime 5 秒持续推进、HUD 98%·255°C·70°C、无 JS 异常；播放时 FFmpeg 进程路径为 `...\runtime\<hash>\runtime\ffmpeg.exe`，未使用系统或 Bambu Studio 的 FFmpeg。无凭据完整单文件 exe 首启：version 3.18.0、printers=0、没有 config.json；精简配置版单文件：connected=true、RUNNING，只解压出 FFmpeg。未向打印机发送运动/温控/任务/AMS 写入。
- **新增工具/测试**：`windows/make_single_exe.py`（从全依赖 zip 生成单 exe；`--slim` 精简；`--keep-all-browser-files` 可取消裁剪）；**53 项自动化测试全部通过**（新增单文件 footer 检测、BAMBU_BUNDLE_DIR 浏览器查找等回归）。基础 exe 16,841,722 B；完整单文件与精简单文件校验值见归档说明与 README-WINDOWS.md。

## v3.10.0 · Windows 全依赖包：内置 Chromium + FFmpeg，不依赖任何外部应用

- 用户要求一个有全部依赖的包，不靠本机任何应用启动。新增 **Windows 全依赖包**：`BambuMonitor.exe`（64位窗口程序、无命令行黑框）+ `browser/`（Chrome for Testing 159.0.8154.112 win64）+ `runtime/ffmpeg.exe`（FFmpeg 5.1.1 gyan.dev essentials build，含 libx264）+ README/config 模板/第三方说明。运行不需要 Python、Docker、Edge、Chrome、Bambu Studio，也不需要系统 PATH 里的 ffmpeg。
- **体积**：压缩包约 **285 MB**（本机已配置 285,076,892 字节 / 无凭据 285,076,578 字节），解压后约 545 MB（内置 Chromium 约 454 MB、FFmpeg 约 75 MB、exe 约 16.8 MB）。这比 v3.9.1 的 16.6 MB 便携包大很多，但这是“包含全部依赖”的代价；浏览器引擎是主要体积来源。旧的 16.6 MB 托盘便携包（需系统 Edge+FFmpeg）不再作为主推，本版归档已由全依赖包替换。
- **启动优先级**：`server._bundled_browser()` 优先使用 exe 同目录 `browser/chrome.exe`（固定 `%LOCALAPPDATA%\BambuDeckMonitor\browser-profile`，不依赖也不干扰系统浏览器配置）；`util.find_ffmpeg()` 在窗口版优先 exe 同目录 `runtime/ffmpeg.exe`，其次才是显式环境变量/系统候选。源码/NAS 模式不变。
- **关闭窗口后驻留右下角**：双击 exe 无命令行窗口；打开包内 Chromium 的监控台应用窗口，并在右下角通知区域出现绿色 Bambu Deck 托盘图标。关闭应用窗口只会断开拉流/释放相机，`BambuMonitor.exe` 仍在托盘运行；右键托盘图标菜单：打开监控台 / 查看运行日志 / **退出 BambuMonitor**（退出才真正关闭服务和相机进程）；双击托盘图标可重新打开界面。托盘图标可能被 Windows 收在 `^` 折叠区。单实例行为沿用 v3.9.1：再次双击 exe 只重新打开已有实例。
- **实测（2026-12-26）**：在“全依赖”解压目录启动 exe（不设置 BAMBU_FFMPEG），真实 H3C connected=true、RUNNING，原始直通在包内 Chromium 159 中播放 1632×1224、HUD 实测 92%·255°C·70°C、无 JS 异常；运行时进程命令行确认使用的 FFmpeg 是包内 `runtime\ffmpeg.exe`。默认启动（不带 --no-browser）实际进程是包内 `browser\chrome.exe --app=http://127.0.0.1:8792/`；终止该窗口的全部 Chrome 进程后 API 仍存活（版本3.18.0、相机 idle、viewers 0），应用和托盘仍在；未更改打印任务，未发送运动/温控/任务/AMS 写入。
- **测试**：53 项自动化测试全部通过（新增“包内 browser/chrome.exe 优先”“冻结版优先 runtime/ffmpeg.exe”回归测试）。exe 16,836,618 字节，SHA-256 `6d5932fd343ec88040f95daf3f6e02cdcadae3f716bc13c07348fd89954fd848`。

## v3.9.1 · Windows 版去掉命令行窗口：系统托盘控制

- 用户反馈 v3.9.0 Windows 版启动后还留着命令行黑框。原因是上一版用 PyInstaller `--console` 生成控制台子系统程序，靠那个窗口看状态和退出。现在改为 **`--windowed` 图形子系统（PE Subsystem=2，无控制台）**：双击只打开 Edge 应用窗口，不再出现命令行窗口。
- **系统托盘控制**：右下角通知区域新增绿色 Bambu Deck 图标。右键菜单：**打开监控台 / 查看运行日志 / 退出 BambuMonitor**；双击托盘图标也可打开监控台。关闭 Edge 窗口后服务留在托盘，点击「退出」才真正结束服务、相机和托盘图标。托盘图标被 Windows 折叠在 `^` 里时展开即可看到。
- **单实例**：双击 exe 时若本机已有 Bambu Deck，直接打开已有界面而不是重新起一份服务；若 8770 被其他程序占用则按原逻辑自动选 8771+ 端口并写日志。
- **窗口版没有 stdout**：启动失败用 Windows 消息框提示并写日志；运行日志写在 exe 旁的 `bambu-monitor.log`。新增 `--tray` / `--no-tray` 供调试；源码/NAS 版保持原命令行。
- **体积与内存变化**：为托盘引入 pystray + Pillow 后，无控制台 exe 为 **16,836,123 字节（约 16.8 MB）**，比 v3.9.0 的 10.4 MB 大；仍不捆绑 FFmpeg。隐藏窗口版实测工作集：应用主进程约 **39.8 MB** + onefile 启动器约 **8.4 MB**（合计约 48 MB；私有内存合计约 23.6 MB）。仍比 Docker/常驻浏览器标签页轻。
- **实测（2026-12-26）**：PE 头 `Subsystem=2 (Windows GUI)`，无控制台窗口；独立目录运行 DEMO 版 `/api/state` 返回 v3.9.1，日志出现“系统托盘已启动”。同目录放本机 config.json 启动真实版：connected=true、RUNNING，`bambu-monitor.log` 正常写入；Edge 实测点击左下圆键后原始直通正常（1680×1080、HUD 83%／255°C／70°C），切控制中心显示 255°C 与九槽，回总览自动恢复，再暂停保留 1680×1080 末帧并释放拉流。没有发送温控/运动/任务/AMS 写入。53 项自动化测试通过。

## v3.9.0 · 降低轮询/渲染开销 + Windows 便携版

- **修复打开页面后每秒启动一次 FFmpeg 的问题（服务端主要内存尖峰来源）**：`App.state()` 每秒被浏览器轮询一次，旧实现每次都执行 `ffmpeg -encoders` 探测 libx264；Windows 上是反复创建/回收约 78 MB 的 ffmpeg.exe 进程。现在 `ffmpeg_has_encoder()` 按可执行文件路径/修改时间缓存，只有首次或 FFmpeg 更新时探测。实测同一进程内 20 次 `app.state()`：旧逻辑（每次重新探测）约 **241 ms**，新逻辑 **7 ms**；10 次轮询期间 FFmpeg 子进程启动 **0 次**（旧逻辑每轮 1 次）。这是打开网页时系统内存/CPU 抖动的大头。
- **只渲染当前标签页**：旧版每秒把总览、控制中心、直播三个面板连同九槽 AMS 的 innerHTML 全部重建一遍。现在 `renderAll` 仅渲染当前视图（总览 / 控制中心 / 直播），切换标签由 `setView()` 立即补渲染；总览页隐藏的控制中心在 4 次轮询中 DOM 变更为 **0**（旧版每秒重建九槽和耗材详情）。页面在后台标签页（`document.hidden`）时不再轮询，回到前台立即刷新。
- **释放暂停封面**：暂停时保留的末帧 Canvas（1280×720 / 1680×1080，约 3.7 / 7.4 MB 位图）在点击继续播放时置 0×0 释放，只在实际暂停时保留；切换设备/停止也会清空。继续播放后实测 poster 恢复 `0×0`。
- **原始 MSE 缓冲收紧**：压缩片段队列上限从 160 段降到 18 段（积压时丢弃最旧片段而不是断线转 MJPEG，并保留初始化段）；解码播放窗口从约 2.4s 跳直播边、>6s 回收改为 **1.25s / 2.5s** 回收，降低浏览器视频解码缓冲占用；停止/失败立即清空队列与 MP4 分片。
- **降低浏览器合成开销**：移除全屏伪元素上的 SVG `feTurbulence` 动态噪声滤镜（改为 48×48 静态 PNG 颗粒，微不可见但不再每帧生成大滤镜表面）；视频上的 HUD 胶囊、播放键、镜头切换器等取消实时 `backdrop-filter` 模糊，保留深色半透明玻璃底色与细边（小尺寸界面仍保持原先的半透明观感），避免播放时持续重算整块模糊层。
- **实测边界（如实说明）**：上面减少的是服务端子进程、DOM 重建和合成/解码缓冲带来的额外占用。页面自身 JS Heap 实测约 **1.0–1.7 MB**，但 Edge/Chromium 自身进程开销仍是整机内存的大头（无头 Edge 1440×900 空页约 0.78 GB、本页面约 0.88 GB、播放 DEMO 约 0.92 GB；数值随进程回收有波动）。浏览器引擎的固有内存不能靠页面代码降到几十 MB；如果整机可用内存很紧，关闭其它标签页/扩展并启用浏览器效率模式。Windows 版服务端（v3.9.0 控制台版）实测：应用主进程工作集约 **32.7 MB**、onefile 启动器进程约 **8.2 MB**（合计约 41 MB；私有内存合计约 21 MB），没有 Docker 常驻。
- **Windows 便携版（v3.9.0）**：新增 `windows/build_windows.py`（PyInstaller onefile），生成约 **10.4 MB** 的 `BambuMonitor.exe`（剔除文档截图，仅内置运行所需 web 资源）。当时仍有控制台窗口；v3.9.1 已改为无窗口托盘版。双击启动本机服务并打开 Edge 应用窗口；默认仅监听 127.0.0.1、无云账号，config/log 写在 exe 同级目录。**不捆绑 FFmpeg**（自动发现本机 Bambu Studio 自带的 ffmpeg.exe，或把 ffmpeg.exe 放到 exe 同目录/bin）；详见 `README-WINDOWS.md`。
- **Windows 冻结版实机验证（2026-12-26，v3.9.0 控制台版）**：生成 `BambuMonitor.exe` v3.9.0 后在独立空目录启动：`/api/health` 返回 3.9.0，静态页面/JS/CSS 从内置 web 资源加载，DEMO 可点击播放；再把本机现有 `config.json` 放到 exe 同目录，日志 `bambu-monitor.log` 正确写到 exe 旁、连接到真实 H3C（connected=true、RUNNING）、FFmpeg 自动找到且 libx264=true。Edge 实测原始直通播放 1680×1080@30fps、HUD 73%/255°C/70°C 正常；切到控制中心后视频停播且显示温度/九槽，返回总览自动恢复播放；暂停保留 1680×1080 封面、拉流释放。全程未发送运动/温控/任务/AMS 写入。
- **测试**：53 项自动化测试全部通过；新增 FFmpeg 探测缓存单测（10 次轮询 0 次启动）、CSS 去掉 feTurbulence/视频 blur、JS 唯一播放切换键/缓冲阈值/暂停海报释放等断言。

## v3.8.3 · 修复全屏时播放键压住任务标题

- 用户全屏截图确认：左下播放/暂停键压住了任务名开头。根因是最早的全屏规则 `.camera-stage:fullscreen .camera-bottom { padding: 34px 30px 26px; }` 特异性高于后来普通卡片的 `.camera-bottom { padding-left: 71px; }`，全屏时左侧又退回30px；播放键仍是left18+宽40（占到58px），任务标题从30px开始，因此重叠。
- 在全屏规则之后补上明确的全屏布局：左下圆形切换键放大到46px、left30px、bottom24px（图标23px，暂停22px），底部信息栏 left padding 98px。按钮右缘=76px，任务小标题和任务名统一从98px开始，留出22px清晰间距；右侧层级/盘号/截图/全屏位置不变。
- 正常卡片仍为left18px、bottom14px、40px圆键、文字从71px开始（13px间距）；全屏与普通状态的播放键都是同一颗玻璃圆键，仅按视口档次略放大。播放/暂停图标切换、HUD、暂停末帧等v3.8.2功能不变。
- 验收：无头Edge不授予真实Fullscreen API，因此改在2730×1536（与用户截图同尺寸）将页面实际样式表中的全部 :fullscreen 规则映射到顶层等价舞台，播放中及暂停后均实测：舞台[0,0,2730,1536]；按钮[30,1466,76,1512]（46×46）；说明小字/任务标题左缘均98px，间距22px、无重叠，标题未受挤压；唯一按钮仍按▶/⏸互斥显示。47项自动化测试通过（v3.8.3当时），截图见 `web/screenshots/modern-fullscreen-demo.png`（离线DEMO合成画面）。

## v3.8.2 · 真正一个按键：播放/暂停同位切换

- v3.8.1 的播放与暂停虽然绑定同一个 DOM 按钮，但待播放时在视频中央显示58px播放键，开始播放后却隐藏并从左下角出现另一个36px暂停键。视觉上像两个不同按键，容易误解，这是不合理的交互设计。
- **改为唯一位于左下角的40px深色玻璃圆形播放/暂停切换键**：待播放时显示白色 ▶ 图标；点击开始拉流后，**同一个位置、同一个大小、同一材质**只把图标切换成 ⏸ 并更新 title/aria-label；再点立即暂停、停止拉流并保留最后帧，图标回到 ▶。不再有中央大按钮，也不再有会移动/变形的按钮。
- 删除原先居中的独立提示 DOM，把“点击播放 · 原始画面 / 实时画面 / 兼容画面”“已暂停 · 点击播放继续”放到这个按键右侧的底部说明小标题（任务标题上方），与暂停图标形成一组；播放时为“正在观看/正在连接相机”。既没有第二套播放提示，也能一眼看出该按键当前控制的状态。
- 悬停/键盘聚焦保留轻微品牌绿反馈；鼠标点击后焦点仍在同一 button 上，再次点击/按 Enter 可继续切换。HUD、原始直通、兼容MJPEG、截图和全屏不变；自动播放仍关闭。版本升级为v3.8.2并重建归档。
- **验证**：Edge 1440×900 DEMO实测页面只有1个 `#btnCameraPlay`、0个独立提示元素；该按钮在待播放、播放中、再次暂停的视口矩形始终 `[303, 507.28, 40, 40]`，图标显示状态依次为 `▶显示/⏸隐藏 → ▶隐藏/⏸显示 → ▶显示/⏸隐藏`，背景同为rgba(9,13,15,.55)。说明小字依次为“点击播放 · 实时画面 / 正在观看 / 已暂停 · 点击播放继续”，HUD仍为58%·245°C·70°C，无JS异常。真机H3C v3.8.2同一轮打印中（只读预览，无运动/温控/任务写入）：初始 ▶ 矩形 `[303,455.53,40,40]`，点击后同一矩形只切为⏸并正常播放原始流，HUD实测4%·245°C·70°C；再次点击回▶、保留1680×1080末帧及HUD，API camera idle、frames0、viewers0。期间还修正了图标类名选择器，确保播放中▶真正隐藏、仅显示⏸。

## v3.8.1 · 播放控件视觉统一

- 中央播放键从醒目的绿色实心大圆改为与右侧 HUD、右下角按钮同一套**深色半透明玻璃**：58px圆形、rgba(9,13,15,.58)底、13px背景模糊、1px低对比亮边框和内高光，白色播放图标；原始直通/MJPEG/DEMO待播放状态使用同一外观，不再让绿色圆块抢过视频画面。
- 仅在鼠标悬停/键盘聚焦时给出轻微品牌绿描边与亮色反馈；原始直通的身份由右上角绿色引擎胶囊和顶部状态表达，不重复用大色块标注。播放中的左下暂停键也去掉实心绿色，缩为36px深色玻璃圆键，与右下截图/全屏按钮同一材质语言。
- 播放提示去掉原先独立的黑色胶囊底，改成按钮下方克制的浅色小字“点击播放 · 原始画面 / 实时画面 / 兼容画面”，不再与顶部状态胶囊重复堆叠。按钮位置、点击播放/暂停保留末帧、HUD与截图功能均不变；自动播放仍为关闭。

## v3.8.0 · 视频叠加实时信息 + 点击才播放（不再自动拉流）

- **播放改为用户主动触发**：首页首次加载、切换打印舱后，不再自动连接 RTSPS/MJPEG，也不自动播放。相机窗中央显示大播放键，下方标注“点击播放 · 原始 H.264 直通”；点击后才启动拉流/解码。再次点击（播放中左下角的暂停键）停止拉流并保留最后一帧作暂停封面，中央重新出现播放键可继续；重新加载页面仍保持“待播放”。
- **信息直接叠加在视频画面上**：播放时右侧以半透明玻璃胶囊纵向显示 **打印进度环形百分比 / 喷嘴当前温度 / 热床当前温度**（例如 58% · 245°C · 70°C），随 /api/state 实时更新，与右侧大进度环和下方温度卡数值一致。暂停保留封面时仍显示最后一帧上的叠加信息；未播放过的黑色待播放页不显示无意义数据。
- **播放器式底部控件**：播放中左下角是暂停按钮；右下角新增相机图标“保存当前画面截图”（原始直通时直接从客户端 video 帧导出PNG，兼容MJPEG也能用，不额外占用打印机相机）和全屏按钮；任务名/层级/盘号继续保留在底部渐变上。相机右上角的原画/兼容引擎切换按钮不变，可在待播放或播放中切换。
- **与原始直通配合**：点击播放后仍走 FFmpeg -c:v copy + 浏览器/GPU 解码，HUD只是DOM叠层，不烧录进原始码流、不改分辨率帧率。原始直通播放中切到控制中心/直播页会停止直通拉流，回到总览且播放意图仍开启时恢复；暂停/关闭页面释放FFmpeg。兼容MJPEG、HLS、双镜头切换和离线DEMO标签均保留。
- **验收**：DEMO在1440×900 Edge 100%下初始待播放零 viewer、无img/video源；点击播放后HUD从隐藏变为显示，值245/70/58%与遥测一致；暂停得到原尺寸PNG封面（demo 1280×720），观众断开，再播放恢复；无JS异常、无横向溢出且首页仍100%完整可见。真机Edge实测原始直通点击播放、暂停/继续、HUD实时值、截图与切镜头见归档验收记录。

## v3.7.0 · 原始输出直通：不在 NAS 转码，由用户端浏览器解码

- **默认预览改为原始 H.264 直通**：NAS 只负责 RTSPS 解封装并把压缩码流按原样重新封装为流式 fMP4（FFmpeg `-c:v copy`），不经过显卡/CPU视频解码、不缩放到1920、不生成JPEG/MJPEG。视频在用户浏览器的 `<video>` / MSE 管线解码；浏览器开启 GPU 加速时自动走本机硬件解码（实际硬解由浏览器/显卡决定，网页不能强制）。适合电视盒子、旧笔记本等客户端硬解能力强的场景，省 NAS CPU。
- **原生分辨率、原生帧率**：真机实测舱内摄像头 MSE 实际视频为 **1680×1080，30fps**，俯视 BirdsEye 在3D打印监控模式为 **1632×1224，30fps**，均为打印机原始 H.264 High，不在 NAS 放大成假4K。来源实测码率约1Mbps，远低于MJPEG转码。运动主体的曝光拖影如果来自相机曝光/运动本身，客户端无法消除；但本模式不会再叠加服务端放大和JPEG重编码带来的软化/模糊。
- **首页可一键选择**：相机窗右上角切换按钮：
  - 绿色 `原画 1680×1080 · 客户端解码`（或俯视 `原画 1632×1224 · 客户端解码`）：原始直通，当前默认，偏好存于本浏览器 `bambu-deck.camera.decode=original`；
  - 灰色 `兼容模式 · NAS转码`：保留原 MJPEG 路径，NAS 解码缩放为1920宽JPEG，适合不支持MSE/H.264的浏览器或调试。点击按钮即时切换，不需要改配置/重启。
- **自研轻量 MSE 客户端**：无外部CDN/第三方JS。`GET /api/camera/original?serial=…` 持续输出 fragmented MP4；前端解析 `ftyp/moov` 从 `avcC` 得到 `avc1.641029` 等实际 codec，`MediaSource.addSourceBuffer` 喂给 video；保持约1–2秒小缓冲并回收旧缓冲，断流自动最多重试2次。浏览器不支持或直通失败会提示并自动回退兼容 MJPEG。演示模式没有真实RTP流，继续显示合成MJPEG，不伪装成原画直通。
- **生命周期/并发**：同一打印机同一时刻只开一个原始流查看页；直通打开时释放MJPEG解码线程（实测 API `camera.state=idle,frames=0`，NAS不产生MJPEG帧）。关闭/离开总览后FFmpeg自动退出；切换舱内/俯视时先断开旧直通，等固件确认新摄像头后重新建立原始流；HLS直播占用时回退共享MJPEG。旧MJPEG窗口/快照/HLS功能继续保留。
- **实机验证（2026-12-25）**：在真实 H3C fw 01.01.03.39 打印中，Edge 浏览器通过直通播放原始流：舱内视频宽高1680×1080、readyState4、currentTime持续推进；俯视1632×1224同样正常播放；客户端模式↔兼容模式双向切换成功，俯视切换后自动重启直通；关闭页面后后端FFmpeg退出、相机回到按需idle。测试后已恢复舱内镜头。浏览器测试关闭了GPU参数，因此验证的是客户端解码链路；实际GPU硬解取决于使用端浏览器设置/显卡。

## v3.6.0 · 双摄像头选择：舱内 / 俯视（BirdsEye）

- **自动读取打印机上报的两个镜头**：真实 H3C 的 `print.ipcam` 报出 `cam_present:[1,5,4]`、`support_liveview_cams:[5,4]` 与 `current_liveview`。按社区实机验证映射：id **4 = `chamber` 舱内摄像头**、id **5 = `birdseye` 俯视摄像头（BirdsEye）**；id1 是内部校准镜头，不向用户暴露。没有安装/未上报双镜头或旧机型时不显示选项。
- **首页相机画面顶部新增分段选择器**：「舱内摄像头｜俯视摄像头」，当前镜头用拓竹绿实心高亮；切换中目标呈脉冲亮边、全部暂时禁用并显示“正在切换到俯视摄像头…”，收到打印机的 `current_liveview` 确认后高亮更新并重新显示新画面。浅色/深色主题均使用同一深色相机窗样式，不增加首页高度。
- **原生协议**：`POST /api/control {"action":"camera_switch","camera":"birdseye"}` → `{"camera":{"sequence_id":"…","command":"change_liveview_cam_idx","camera_id":5,"peer_name":"studio","version":1}}`。camera 命名空间命令经 MQTT **QoS1** 发送；打印机数值回执 `result:0` 归一化为 `acked`，之后以 `ipcam.current_liveview` 实际变化确认。严格只允许已上报的4/5，拒绝重复选当前镜头。
- **切换不残留旧画面**：后端发送后清空旧帧并停止旧解码线程，等待上报目标 id 后重新打开 RTSP；超时7秒自动恢复原镜头。前端的“切换中”状态也设超时提示，避免按钮卡死。相机缓冲刷新后原 MJPEG 页面连接直接显示新镜头；HLS/快照取到的也是新实况帧。
- **同一时间只有一路实况**：切换是打印机全局设置，Bambu Studio、Handy、打印机屏幕和其它浏览器会一起换镜头；不影响正在打印的任务，不发送运动/热管理/AMS 指令。实机测试时任务仍继续运行，进度正常推进。
- **4K 的适用边界**：官方硬件页说明8MP BirdsEye在 **2D 俯拍创作模式** 下才达到 **3264×2448@10fps**；3D打印监控模式是1632×1224@30fps。实机原始流与回到舱内后的尺寸已用 ffmpeg 直接核对。v3.6尚不支持原生4K采集，也没有可用的公开局域网切换命令；页面显示的1920×1440是上采样，不应标为4K。
- **真实 H3C fw 01.01.03.39 · 2026-12-25 已双向验证**：在打印中通过网页点击「俯视摄像头」→ 打印机上报 `current_liveview 4→5`、回执 acked、成功输出俯视画面；实测固件 **3D打印监控模式** 的原始 RTSPS 为 **1632×1224@30fps H.264**，当时页面显示的1920×1440属于编码器放大，**不是原生4K**。再选择「舱内摄像头」→ `5→4`、acked、恢复舱内画面 **1920×1234、约33.6fps**。验证后已恢复原来的舱内镜头。**本次只实测了摄像头选择指令；温控、风速、灯光、任务/速度、AMS进退料仍未向真机写入。**

## v3.5.0 · 控制位置优化 + 耗材管理 + 首页 100% 全览

- **当前打印 → 速度控制**：四档速度（静音 50% / 标准 100% / 运动 125% / 狂暴 166%）直接放在首页「当前打印」卡片下半部，当前档位高亮；仅打印中/暂停可点，与后端 `print_speed` 原生指令和 ACK 回执一致。卡片里原先独立占一行的提示已收进同一条工具栏，不增加无谓高度。
- **首页新增舱内灯，只用一个按钮**：暂停 / 继续 / 停止旁边新增单个「舱内灯 开/关」按钮，点一下切换状态；点亮时整颗按钮转绿，关闭恢复中性。复用原生 `ledctrl / chamber_light`，与「控制中心 → 舱内照明」同步；打印中仍可使用。
- **控制中心加入「耗材管理」**：原底部「打印任务与速度」整块删除（暂停/继续/停止本来就在首页，速度已搬到首页）。替换为全宽耗材管理面板：AMS 3H 九槽卡片（真实耗材色、槽号、材质、余量/克数、供料中绿色徽标与当前选中描边）、两路烘干区温度/湿度；点任一槽位即选为进退料目标，右侧集中提供锁定状态、AMS 单元/槽位下拉、进料、退料与安全警告。打印中/暂停/准备时进料退料仍锁定，空闲才可用。
- **首页 100% 浏览器缩放下完整可见**：桌面版改为高度受控的紧凑网格——大相机保持 16:9，右侧四格关键指标排成一行，速度与标题同一行并入当前打印卡，下面温度、气流、耗材仓三张有用卡片并排，不再把页面拉成长条。已用无头浏览器在 **1440×900、100%（含离线 DEMO 提示条）** 实测：浅色与深色主题 `#views scrollHeight == clientHeight == 737px`，无需纵向滚动即可看到全部首页；1920×1040 同样完整（875/875）。真实连接没有 DEMO 条，还会多出约 39px 空间。窄屏/手机保留自适应纵向布局。
- **两个主题同步适配**：默认官方 Studio 浅色主题为白卡、薄荷选中、拓竹绿按钮；用户截图使用的深色主题为新组件提供同款深石墨＋品牌绿样式。新控件的深色高亮沿用浏览器之前保存的主题选择。
- **保留 v3.4 的方向**：只保留现代控制台；旧 F101/绿黑面板、全量遥测界面及已废弃的前端/导出代码均已从源码清除。参考官方 Studio 设备页的中性色、品牌绿、相机与任务信息组织，温度/气流/耗材维持在首页一眼可见。仍无云账号登录；兼容 MJPEG 模式仍支持1920宽/JPEG质量2，v3.7起首页默认改为不转码的原始H.264直通。

![控制中心 · 耗材管理（离线演示，官方浅色主题）](web/screenshots/modern-material-management.png)

> 上图为 `--demo` 的浅色控制中心；深色主题同样适配，仓库截图目录提供 `modern-material-management-dark.png`，真实 H3C 原始直通的暂停保留末帧画面见私有完整包内 `modern-studio-real.png`（真实截图不随无凭据公开包提供）。控制中心比首页信息更多，可纵向滚动查看耗材面板。

## 字体与配色

| 层级 | 处理 |
| --- | --- |
| 界面底色 | `#F0F3F1` 中性冷浅灰；卡片纯白，细边 `#DFE6E1`，轻阴影，不再使用暖米色/橙色 |
| 品牌强调 | 拓竹官方绿 `#00AE41`，主按钮亮态约 `#00AE42–#00C853`；浅薄荷选中底 `#E5F6EC` |
| 文字 | 主文字 `#202923`，说明 `#68766C`；温控绿 `#008F3D` 用于操作文字，危险操作独立红色 |
| 字阶 | 打印机名 28–33px、卡片标题 19–21px、温度大数字 38px、主进度 40px；辅助说明 11.5–13px，移除了难读的 9px 微字 |
| 数字 | Bahnschrift/DIN 数字字体统一读数；状态标签、统计值、导航与按钮的字重成体系 |

新的官方浅色主题是新偏好键默认（旧的暗色/荧光黄绿选择不会带回）；右上角主题按钮仍可切到深色夜间版，两者共用同一布局与数据。

## 功能总览

| 需求 | v3.18.0 实现与验证 |
| --- | --- |
| NAS 部署、实时观看 | 原生 Docker/Compose，零第三方 Python 依赖。H3C RTSPS 322：v3.7 默认 ffmpeg `-c:v copy` 原始 H.264 直通，用户端浏览器解码（实测原生1680×1080舱内/1632×1224俯视，约30fps、约1Mbps）；也可点按钮切回 NAS 硬解 MJPEG 兼容模式（默认最大1920宽/JPEG q2；无人观看约6秒释放）。HLS直播仍沿用兼容编码管线 |
| 免登录、只用局域网 | 只连打印机 `ip:8883` 的 `bblp + 访问码`。旧 v2 配置自动迁到 v3，`cloud`、账号、Token、云设备全部移除；唯一的现代控制台与后端均无云端登录请求 |
| 不要 XYZ，但要真控制 | 移除运动/归零/挤出/自由 G-code/文件操作。H3C 原生热管理、三路风速、舱灯、任务/速度、AMS 3H 进料退料；白名单 + 物理范围 + 状态联锁 + ACK 回执 |
| 温度 / 风扇 / 灯光 | 喷嘴、热床、腔体加热目标；右辅助、左辅助、腔体循环三路原生风速；舱内灯开关。自动风扇只读，不提供假按钮 |
| AMS 供料 | 首页「耗材仓」显示 AMS 3H 九槽色环、当前槽材质与余量、烘干区；「控制中心 → 进料与退料」提供单元/槽位下拉、进料、退料。进料加热并切换到目标槽对应热端，退料仅当前供料槽，提示 AMS 3H 无回卷/可能需手拉余丝 |
| 数据读取（仅内部） | MQTT 原始 JSON 递归合并、零丢弃。真实单帧约 17.6 KB、1158–1163 个叶子字段，仅用于生成首页/控制中心需要的温度、进度、气流、AMS 等归一化读数。v3.5 已清除「全量遥测」界面、前端查看器、原始快照 API 与导出代码 |
| 官方视频接入 + 直播 | NAS 直接输出 **H.264/HLS** 给 OBS 媒体源 → OBS Virtual Camera → 直播软件；另有 MJPEG 与可选 RTMP/RTMPS/SRT 转发；教程 `/tutorial` 与 VIDEO-TUTORIAL.md |

## 60 秒预览（不接打印机）

需要 Python 3.10+，运行时零第三方依赖（Docker 固定 Python 3.13）。

```bash
cd tools/bambu-monitor
python bambu_monitor.py --demo --port 8770 --no-browser
# 打开 http://127.0.0.1:8770/
```

两台模拟 H3C：**Aurora 工作台**正在打印，温控/风速锁定，灯光、暂停、继续、速度、停止可用；**H3C 热管理实验台**空闲，可调三路温度、三路风速、灯光并看即时回执。切到空闲机再进「控制中心」体验。

## 接入真机

### NAS Docker（推荐）

把发布包上传 NAS 解压（目录内应直接看到 `Dockerfile`、`docker-compose.yml`）：

```bash
docker compose up -d --build
docker compose logs -f --tail=100
```

> **报 docker.fnnas.com ... 401 Unauthorized？** 是 NAS 的 registry mirror 拉官方 python 基础镜像认证失败。新版已恢复旧版 compose 使用的 docker.m.daocloud.io/library/python:3.13-slim-bookworm 引用并保留本地构建策略；也可用 BAMBU_BASE_IMAGE=本地已有镜像 完全离线构建。先用 docker images 查看旧版留下的 ambu-monitor:local 或 DaoCloud python 镜像。

访问 `http://NAS局域网IP:8770/` →「接入打印机」→ 填 IP、序列号、访问码（打印机屏幕：设置 → 仅局域网 → 访问码）。H3C 看画面还需打开 **局域网模式实况 / LAN Only Liveview**。发布 zip **有意不含任何真实访问码/Token**；Synology/QNAP、host 网络、镜像加速、升级与排错见 **[DEPLOY-NAS.md](DEPLOY-NAS.md)**。

### 本机直接运行

```bash
cd tools/bambu-monitor
python bambu_monitor.py --port 8770          # 默认只监听 127.0.0.1
# 确需让局域网其它设备访问：
python bambu_monitor.py --host 0.0.0.0 --port 8770
```

**Windows 极简单文件（v3.18.0，推荐）**：只需一个约 **16 MB** 的 exe，不内置 Chromium/FFmpeg；使用 Windows 自带 Edge（或 Chrome）显示界面，并以开源 WebCodecs 在本机解码原始 H.264。纯 Python RTSPS/H.264 解包，无命令行窗口，关闭窗口驻留右下角托盘，右键可退出。需要 MJPEG/HLS 或完全不依赖本机 Edge 时使用 v3.11.0 的全依赖（247 MiB）/精简单文件（45 MiB）；详见 **[README-WINDOWS.md](README-WINDOWS.md)**。旧的全依赖文件夹版（285 MB zip，v3.10.0）仍保存在历史归档中；旧 v2.1.3 带云登录/运动控制 exe 已淘汰，不要继续用。

## 控制能力与安全边界

### 能到达打印机的全部写入

| 动作 | 原生命令 | 允许条件 |
| --- | --- | --- |
| 喷嘴目标 | `print.command=set_nozzle_temp, extruder_index=0, target_temp` | 仅空闲/完成/失败，整数 0–350 ℃ |
| 热床目标 | `print.command=set_bed_temp, temp` | 同上，0–120 ℃ |
| 腔体加热 | `print.command=set_ctt, ctt_val` | 同上，仅 **0 或 40–65 ℃**。低于 40 ℃ 固件不启动加热，后端拒绝 1–39，不制造“设了没用”假象 |
| 右/左辅助、腔体循环风速 | `print.command=set_fan, fan_index=2/10/15, speed` | 仅空闲类状态，0–100%，10% 步进 |
| 舱内照明 | `system.command=ledctrl, led_node=chamber_light, led_mode=on/off` | 空闲或打印中；只控制真实上报且可控的灯，不盲切 `work_light` |
| 暂停 / 继续 / 停止 | `print.command=pause/resume/stop` | 校验当前任务状态；停止需二次确认 |
| 速度档位 | `print.command=print_speed, param=1..4` | 仅打印中/暂停，四档：静音 50% / 标准 100% / 运动 125% / 狂暴 166% |
| AMS 3H 进料 | `print.command=ams_change_filament, ams_id=32, target=32, slot_id=k, extruder_id=0, curr_temp, tar_temp` | 仅空闲/完成/失败；槽位须有料并识别到类型，不能是已供料槽；温度取目标与当前热端耗材喷嘴范围中值，实机槽0 230–270℃→250℃、当前槽3 230–260℃→245℃ |
| AMS 3H 退料 | 同上 `target=255, slot_id=255-k, extruder_id=0` | 仅空闲类状态，必须选中当前 `tray_now` 供料槽；AMS 3H 无回卷，退料后可能需手动抽丝 |

**真机写入验证状态（必须如实说明）**：探测和打印期间对真实 H3C **没有发送过任何温控、风速、灯光、任务或 AMS 写入**；唯一在真机写入过的控制是 v3.6 的摄像头选择指令（2026-12-25 双向实测成功并已还原原镜头，见上）。其余命令与联锁依据官方 BambuStudio 源码（含 AMS 3H 直连齿条 `PageFilament.cpp` / `DevFilaSystem` 协议）及社区实机验证 PR 构造；当前载荷：进料目标 `32→32, slot=k`，退料 `255, slot=255-k`。完整 UI → API → ACK → 状态回流在离线 H3C 双胞胎上通过，53 项自动化测试覆盖范围/状态机/空槽/非当前槽退料、摄像头切换、原始流copy-only、FFmpeg探测缓存与 MQTT QoS1。真实空闲窗口的温控/AMS等写入回执仍待确认；若固件拒绝，回执会显示 rejected，不会伪装成功。

### 明确不存在的能力

XYZ 点动、归零、调平、挤出/回抽、手动换刀、任意自由 G-code、从 SD 卡启动打印、删除文件、AMS 烘干、固件升级。对前端/API 请求这些动作只会 400，代码里没有构造载荷的路径。**AMS 仅开放 H3C/P3C AMS 3H 的进料、退料，不开放手动机架移动或烘干。**

### 其它保护

- 默认仅监听 `127.0.0.1`；Docker 才显式 `0.0.0.0`。**无账号 = 能访问 NAS:8770 的局域网设备都能操作**，不要把端口映射到公网。
- 写接口拒绝跨站浏览器请求；访问码不出现在状态 API、日志或界面回显。设置可关「允许控制」→ 后端写接口全部 403；可关相机 → 停止拉流与直播。
- 直推目标只保存在内存，不写配置/日志，API 仅返回脱敏结果。没有真实 RTMP/SRT 目的地，未声称公网开播成功。

## 数据层：完整采集，只呈现有用信息

v3.4 已移除原始遥测树界面（导航、页面、搜索/导出按钮均不在发布包）。底层 `TelemetryStore` 仍递归合并每个 `push_status` / `get_version`，保留未知字段，供归一化状态、温控、气流、AMS 与安全联锁使用；真实 H3C 单帧约 1158–1163 个叶子字段。首页和 API 只展示对监控/控制有用的归一化读数，不把原始 JSON 堆在用户面前。

## 直播：从官方虚拟摄像头到 NAS

官方 Wiki 是 **Windows Bambu Studio「直播」→ `cameratools/ffmpeg.sdp`（本地 RTP/UDP）→ OBS 媒体源 → OBS Virtual Camera → 直播软件**。NAS 通常没有桌面 Studio，本项目把第一步放到 NAS 上完成，OBS 之后步骤沿用官方。

```text
官方：Bambu Studio → ffmpeg.sdp (RTP/UDP) → OBS → OBS Virtual Camera → 哔哩哔哩直播姬等
本软件：打印舱 RTSPS → Bambu Deck H.264/HLS → OBS → OBS Virtual Camera → 直播软件
```

1. 「直播输出」点 **开启 HLS 直播输出**，状态变「正在直播」。
2. 复制 `http://NAS-IP:8770/api/live/hls/<序列号>/index.m3u8`（把地址换成 OBS 可访问的 NAS IP）。
3. OBS → 来源 + → **媒体源** → 取消本地文件 → 填地址 → 确定。
4. OBS「启动虚拟摄像机」→ 直播软件选 `OBS Virtual Camera`。

- HLS 是给 OBS/VLC/支持 HLS 的软件的**拉流接口**；首次 GET `index.m3u8` 会按需启动编码器。MJPEG `/api/camera/stream?serial=…` 可用于浏览器/VLC/大屏。
- 若平台直接给 RTMP/RTMPS/SRT ingest 地址，可在 DIRECT RELAY 粘贴由 NAS 直接转发；OBS 桥接请用虚拟摄像机路线。
- **实测**：合成流多段滚动、HLS 解码通过；真实 H3C 相机 → HLS 成功生成 `#EXTM3U` 与 2 秒分片，ffmpeg 探测 **H.264 yuv420p、1280×822、15 fps、约 3.2 Mbps TS**，停止后资源释放。RTMP/SRT 仅验证白名单/脱敏/进程管理，未实测真实目的地。

详细步骤、延迟与排错见 **[VIDEO-TUTORIAL.md](VIDEO-TUTORIAL.md)**，应用内 `/tutorial`。

## API、测试与目录

- API 参考 **[API.md](API.md)**，运行中 `/api/docs`。端点含归一化状态、白名单控制、MJPEG、HLS、直播启停/转发；完整原始 JSON 只在后端内部采集，不对外暴露。
- 测试：

```bash
cd tools/bambu-monitor
python -m unittest discover -s tests -v
# 含真实 ffmpeg 的 HLS 集成测试（需要 ffmpeg + libx264）：
BAMBU_RUN_MEDIA_TESTS=1 python -m unittest discover -s tests -v
```

- 本机验收（更新至 2026-12-26）：**53 项自动化测试全部通过**（含 AMS 载荷/范围/联锁、HLS、双摄像头选择、MQTT QoS1 报文顺序、原始流copy-only命令/单viewer约束、v3.8无autoplay播放控件/HUD标记）。v3.8真机 H3C fw01.01.03.39（当时已完成打印，俯视镜头）Edge实测：打开首页处于待播放，video无流src、无自动请求，API相机idle/MJPEG frames0；点击中央绿色播放键才开始原始直通，原生视频1632×1224 readyState4/currentTime推进，右侧HUD实测100%·19°C·18°C与/api/state一致；暂停后停止直通、保留1632×1224客户端PNG末帧并继续叠显信息，中央播放键恢复；继续播放生成新blob且MSE正常；切兼容MJPEG后NAS实际出帧，再切回原画FFmpeg仅copy；截图按钮导出真实原始帧PNG（文件签名确认1632×1224）。无JS异常、1440×900首页仍完整无滚动。验证浏览器使用软件渲染参数，因此验证的是客户端解码/HUD链路，不声明测试机GPU硬解。v3.7真实H3C Edge实测默认原始直通：舱内1680×1080、俯视1632×1224，MSE播放currentTime持续推进且API的MJPEG帧计数保持0；原画↔兼容切换成功，关闭页面进程释放；测试浏览器启用软件渲染参数，因此验证客户端解码链路而非具体GPU硬解。v3.6 真实 H3C 打印中验证舱内/俯视双向切换；原始俯视 RTSPS 实测1632×1224@30fps（应用编码显示1920×1440为放大，不是原生4K），恢复舱内1920×1234约33.6fps，无 JS 异常，测试后恢复原镜头。v3.4 真机只读复测 H3C fw 01.01.03.39 返回 connected=true、RUNNING 46%、喷嘴255/70/35℃、1920×1234@30fps 相机与 9 槽 AMS；浏览器实测新版浅色桌面首页与控制中心，无 JS 异常。v3.3 阶段已实测 1920×1234、D3D11VA、约30fps、动态320–416 KB/帧，此前 D3D11VA 280帧 MJPEG 与 HLS TS 可解码。
- v3.9.0 内存优化与 Windows 实机：20 次 `App.state()` 从每次重新探测约 241 ms 降到 7 ms；缓存后 10 次轮询 FFmpeg 子进程启动 0 次（旧逻辑每轮 1 次）。总览页隐藏控制中心 4 次轮询 DOM 变更 0；继续播放后 poster canvas 释放为 0×0。控制台版 Windows onefile `BambuMonitor.exe` 10,407,596 字节，独立目录 DEMO/现有 config 均验证；frozen 应用主进程工作集约 32.7 MB + onefile 启动器约 8.2 MB（私有内存合计约 21 MB），真实原始直通 1680×1080 播放、HUD 73%·255°C·70°C，切控制中心停播且显示温度/九槽，回总览自动恢复，暂停保留末帧并释放。浏览器引擎固有开销（如无头 Edge 数百 MB）不在网页可控范围内，未声称可消除。
- **未在本机实测**：Linux Docker 引擎/群晖/威联通容器运行、真实 RTMP/SRT 推流目的地。Docker 配置按标准编写，首次构建以 NAS 日志为准。

```text
tools/bambu-monitor/
├─ bambu_monitor.py            # 入口
├─ bambu_deck/                 # app/control/status/runtime/media/mqtt/util/server
├─ web/                        # index/app.* = 唯一的官方 Studio 风格现代控制台；教程/截图
├─ tests/                      # 标准库 unittest
├─ config/config.example.json  # 无凭据模板；真实 config.json 私有且不随 zip
├─ Dockerfile / docker-compose*.yml
├─ README.md / DEPLOY-NAS.md / VIDEO-TUTORIAL.md / API.md
├─ config.json                 # 本机私有配置（gitignore；公开源码归档不含；请勿外传）
└─ （发布打包在项目根目录 BambuMonitor-v3.18.0-完整部署包.zip）

（旧 BambuMonitor.exe / build 已移除，不再发布 v2 二进制。）
```

## 协议依据、致谢与边界

**主要参考项目**：

- **[Kevincoooool/KSDIY-F101](https://github.com/Kevincoooool/KSDIY-F101)**（开源全志 F101S3 触摸屏开发板与拓竹无线屏应用，仓库未声明 LICENSE）：本地原始目录 `KSDIY-F101-master` 来自该项目；v3.1–v3.3 曾参考其拓展屏/网页风格，v3.4 起这些旧界面已删除。
- **[ou0826/bambu-monitor](https://github.com/ou0826/bambu-monitor)**（拓竹打印机 Windows 桌面监控，MIT License，Copyright (c) 2026 BambuMonitor contributors）：局域网直连 MQTT 状态/通知/控制等设计参考；本项目独立重写为纯局域网 Web 控制台，未复制其源码（MIT 声明见仓库根目录 `THIRD-PARTY-NOTICES.md`）。

**其它协议与资料参考**：

- **Bambu Lab 官方 Wiki**[Bambu Lab 打印机的直播功能](https://wiki.bambulab.com/zh/software/bambu-studio/virtual-camera)。
- **BambuStudio 官方开源代码**（https://github.com/bambulab/BambuStudio）：`DeviceCore/DevFan.*`、`DevChamber*`、`DevLamp*`、`DevNozzleRackCtrl.cpp`、`DeviceManager.cpp`、`resources/printers/N10.json`（`virtual_camera enabled`；喷嘴 0–350、热床 0–120、腔体 0–65/阈值 40；可控风扇索引 2/10/15）。
- **ha-bambulab**（https://github.com/greghesp/ha-bambulab）与 **Bambuddy PR #3490**（https://github.com/maziggy/bambuddy/pull/3490，H3C 实机验证贡献）：airduct 五路、AMS 3H 九槽、存在位与九热端、`ams_change_filament` 直连齿条进料/退料编码（PR 说明按 Bambu Studio 02.09 `PageFilament.cpp` 并在真机验证），用于交叉核对；本项目重新实现。
- **Bambu Studio 官方界面参考**：v3.4 现代控制台的中性浅色面板、深色相机舞台、拓竹绿操作强调与设备面板信息组织，参考用户提供的官方 Studio 设备页截图重新设计；是独立第三方 Web 控制台，不是 Studio 的源码移植。
- **xTouch-CN** 开源拓展屏（https://github.com/tbc0309/xTouch-CN ，上游 xTouch：https://github.com/xperiments-in/xtouch ）：参考 `device.h`/`mqtt.h`/`protocol_telemetry.h` 的新协议命令用法；未复制其 GPL 代码或界面素材。
- 工作区官方离线 OTA 固件仅保留为存档，本项目不安装、不修改、不逆向固件镜像；结论来自公开 Studio 源码、实机只读遥测与社区资料。非官方第三方工具，与 Bambu Lab 无隶属关系。

**已知边界**：H3C 手动可控仅右辅助/左辅助/腔体循环三路；模型冷却、排风、喉管风扇由固件闭环，只显示实报转速；社区追踪的 PrintTool 机架风扇没有独立可读可写字段，不伪造。喷嘴温控只调当前挂载热端；AMS 进料会由固件按目标槽自动换刀并加热，不提供手动换刀、挤出电机点动或烘干。相机同一时刻只接受一路连接：本项目在多个浏览器客户端/HLS/转发间复用同一解码源，但会与 Studio/手机 App 实时预览竞争，占用时界面给出原因。原生命令随固件可能变化，报障请附固件版本、脱敏遥测 JSON、回执状态。
