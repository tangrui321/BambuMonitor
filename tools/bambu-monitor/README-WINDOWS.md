# Bambu Deck · Windows 秒开版（v3.19.3）

Rust 后端 + 系统 Edge 应用窗口（--app，复用你的默认 profile / 热启动）。双击秒开、界面是完整网页 Studio、没有访客标记、吃到 Edge 的 Startup boost 热启动，基本不转圈。

## 为什么之前会转圈

上一版（v3.19.1）我给 Edge 指定了独立的 --user-data-dir，本意是"不污染你的 Edge、档案隔离"。但 Edge 的热启动（Startup boost）是绑定默认 profile 的后台常驻进程的——一旦换独立 profile，Edge 就当成全新实例，每次都冷启动，于是双击后鼠标转圈几秒等 Edge 冷起来。

v3.19.3 改回默认 profile + --app：

- 若你的 Edge 已开着 / 开了「启动加速」→ 直接复用那个热实例，实测窗口约 0.35 秒出现（冷启动约 0.7 秒）。
- --app 独立窗口：无地址栏/标签、标题栏就是「Bambu Deck · 局域网打印舱」、没有「访客」字样。

## 实测

| 项目 | 数值 |
| --- | --- |
| Rust 后端就绪（/api/health） | 约 82–180 ms |
| 进程 idle（WaitForInputIdle） | 约 19 ms |
| Edge 窗口出现（Edge 已热） | 约 350 ms |
| Edge 窗口出现（Edge 冷启动） | 约 700 ms |
| 单文件 exe | 约 1.78 MB |

## v3.19.3 又修了一个启动早期隐患

以前双击时，程序会先**串行探测 8770~8789 共 20 个端口**做单实例检查（每个最多等 250ms），慢机器/特定网络栈下这段会累计好几秒，而且它发生在**打开 Edge 之前**——这正是"双击后鼠标转圈好几秒才出窗口"的一个真实来源。现在改成：**直接占用端口，只有端口被占时才探测一次**。实测进程 idle 降到约 23ms，重复启动 12ms 即聚焦已有窗口退出。

## 画面卡顿修复

排查发现原回传是「浏览器 poll 一次才读一帧」的拉取模型：浏览器解码或网络稍有抖动，积压就堆在内核 TCP 缓冲，恢复时一次性 burst 吐旧帧，表现为越看越卡、延迟越来越大。现在改为：后端起一个**独立读流任务**持续把 RTSPS 读空、解出帧写入 watch 通道（只保留最新一帧），HTTP 每次只发最新帧。浏览器慢就自动丢弃中间帧，**延迟恒定、不再累积**。实测慢消费者下后端内存稳定在约 17MB 不增长，断线可重连。

## 使用

1. 双击 exe：后端秒起，Edge 以应用窗口打开监控台（复用你已运行的 Edge → 几乎不转圈）。
2. 首页不自动播放；点播放开始实时画面，再点暂停保留末帧。
3. 舱内/俯视切换、截图、全屏、温度/进度 HUD、接入打印机等完整网页功能。
4. 关窗驻留右下角托盘；单击托盘重新打开窗口；右键「退出 BambuMonitor」彻底退出。
5. 无凭据版初始无打印机，在网页「接入打印机」填 IP/序列号/访问码添加；配置与已配置版隔离。

## 命令行参数

~~~powershell
.\BambuMonitor.exe                 # 默认：Edge 应用窗口（复用热启动，秒开，无访客标记）
.\BambuMonitor.exe --native-ui     # 可选：纯 Rust 原生窗口（不打开 Edge、内存更省，但界面较朴素）
.\BambuMonitor.exe --no-browser    # 只启动后台服务与托盘，不弹窗口
.\BambuMonitor.exe --port 8770     # 指定端口
~~~

## 取舍（说清楚）

- 热启动优先：本版用你默认的 Edge profile，好处是秒开不转圈；代价是这个 --app 窗口归属于你现有的 Edge 实例（任务管理器里在 Edge 组下），网页的少量 localStorage 会写到默认 profile。程序数据都在本地 Rust 后端，不依赖浏览器存储。
- 想要完全不碰你 Edge 配置，或想要双击零浏览器等待：用 --native-ui（纯 Rust 原生窗口，进程自己直接开窗口）。
- 想进一步减少冷启动转圈：在 Edge 设置里开启「启动加速 / Startup boost」，让 Edge 常驻，之后双击基本无等待。

## 从源码重建

需要 Rust 1.101+（cargo）、Windows x64；GNU 目标需 dlltool.exe 与 as.exe（脚本自动尝试本机 ANSYS MinGW，否则把 MinGW-w64 的 bin 加入 PATH）：

~~~powershell
python windows\build_rust.py
~~~

输出到 归档/BambuMonitor-v3.19.3/：
- BambuMonitor-v3.19.3-Windows-秒开-Edge界面-本机已配置.exe
- BambuMonitor-v3.19.3-Windows-秒开-Edge界面-无凭据.exe
