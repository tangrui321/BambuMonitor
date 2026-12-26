# Bambu Deck · Windows 极简单文件版（v3.14.2）

纯局域网监控台的 Windows x64 独立程序。**不内置完整浏览器，也不内置 FFmpeg/播放器**：实时相机的 RTSPS 认证、RTP 解包由纯 Python 完成，H.264 解码直接交给 Windows 自带 Edge/Chrome 的原生 WebCodecs。只需一个 exe，没有命令行黑框，右下角托盘图标右键可退出。

## 版本怎么选

| 版本 | 大小 | 内置组件 | 依赖 | 适用 |
| --- | ---: | --- | --- | --- |
| **极简单文件**（本版新增，推荐） | 约 **10.0 MiB**（10,399,697 字节，已配置） | Python 运行时、托盘、约 16 KB 的纯 Python RTSPS/H.264 解包代码；**不含 Chromium / FFmpeg** | Windows 10/11 自带的 **Edge**（或 Chrome）提供窗口与 WebCodecs 解码 | 只看看实时原始画面、尽量小 |
| 全依赖单文件（v3.11.0） | 约 247 MiB | Python + Chromium 159 + FFmpeg 5.1.1 | 无，完全独立 | 不能依赖系统 Edge；要零外部应用 |
| 精简单文件（v3.11.0） | 约 45 MiB | Python + 内嵌 FFmpeg，不含浏览器 | 需系统 Edge/Chrome | 要 HLS/MJPEG 兼容回退但想省空间 |

> 极简版与全依赖版的取舍：想完全不塞浏览器/播放器，就必须复用操作系统自带的浏览器渲染与解码能力（Windows 10/11 自带 Edge，Chromium 内核、开源）。真正“一个字节都不依赖本机”时只能把 Chromium+FFmpeg 打包进去，体积就有 ~247 MiB。极简版把这些都省掉，只剩 **约 16 MB**。

## 使用

> **直接打开 + 缓存秒开（v3.14.2）**：8 KB 原生启动器首次把 onedir 运行时解压缓存到 LocalAppData，之后直接启动缓存程序，不再每次自解压；无 pystray/Pillow，改用 Win32 原生托盘。实测冷启动可见窗口约 0.68 秒、热启动约 0.42 秒，单文件约 10 MB；启动动画已彻底移除。默认复用你已在运行的 Windows Edge/Chrome 浏览器进程，并为已配置版/无凭据版各建一个独立 profile（`BambuDeckMonitor_Configured` / `BambuDeckMonitor_Clean`），既不混用你的日常浏览器数据，也几乎不需要等待浏览器冷启动；实测可见窗口约 0.3–0.9 秒。若不想在 Edge/Chrome 中增加这两个专用 profile，加 `--isolated-browser` 启动（退回独立 user-data-dir，稍慢但完全不碰系统浏览器 profile）。

1. 只下载一个 exe（如 `BambuMonitor-v3.14.2-Windows-极简单文件-本机已配置.exe`），放在任意可写文件夹，双击运行。无需其他文件或文件夹。
2. 没有命令行窗口；右下角通知区域出现绿色 **Bambu Deck** 托盘图标，随后用系统自带 Edge（或已装 Chrome）打开监控台的应用窗口。**Edge/Chrome 不是随包附带的，是 Windows 系统自带/系统已装。**
3. **关闭监控台窗口（默认）**：释放相机与浏览器窗口，**程序与绿色托盘图标继续驻留右下角**；单击托盘图标或右键 →「打开监控台」可重新打开窗口，再次双击 exe 也只会打开已有实例，不会启动第二份服务。想关闭窗口即完全退出（含托盘），启动时加 `--exit-on-close`。
4. **窗口打开期间**，右下角仍有绿色托盘图标；右键 **「退出 BambuMonitor」** 可随时彻底退出（还有「打开监控台 / 查看运行日志」）。托盘图标可能被 Windows 收在右下角 `^` 折叠区里。关闭窗口与右键退出都会结束全部进程；区别是右键退出无需先关窗口。
5. 首次启动仅将内嵌的打印机配置/精简标记写到当前 edition 的独立档案目录（极小文件，不是 Chromium）：
   - **已配置版**：`%LOCALAPPDATA%\BambuDeckMonitor\configured\`；首次从内嵌配置生成 `config.json`（含访问码），以后不覆盖修改。
   - **无凭据版**：`%LOCALAPPDATA%\BambuDeckMonitor\clean\`；初次启动没有 config.json/printer（printers=0），直到你自己在界面添加打印机。
   - 两者日志、runtime 标记、浏览器 `browser-profile`（localStorage）完全隔离；无凭据版**不会**读取旧版/已配置版保存在同机 Windows 账号下的访问码或打印机配置。旧共享根位置 `%LOCALAPPDATA%\BambuDeckMonitor\config.json` 不再被 v3.14.2 读取。
6. 点击视频左下角圆形播放键才开始实时画面，同一个键再点即暂停并保留末帧；在极简模式下画面由 **纯 Python RTSPS 客户端 + 系统浏览器 WebCodecs** 提供：
   - 原始 H.264 不转码，不打包 FFmpeg；实测 1632×1224、约 30fps，浏览器开启 GPU 加速时由系统解码器硬件解码；
   - **极简版仅支持原始画面**：没有内置 FFmpeg，所以兼容 MJPEG / HLS / RTMP/SRT 推流在极简版中不可用（界面显示对应按钮禁用或提示）；需要这些功能请用 v3.11.0 的全依赖/精简单文件；
   - 浏览器关闭或切到控制中心后拉流断开释放；回到总览且仍处于播放意图时自动重连。相机切换、暂停末帧、截图、HUD 都保留。

## 极简版与完整版功能对照

| 功能 | 极简单文件 | 全依赖单文件 |
| --- | --- | --- |
| 原始 H.264 实时画面 | 纯 Python RTSPS + WebCodecs | FFmpeg-RTSP 解包 + MSE，或系统无 FFmpeg 时自动走原生 |
| 兼容 MJPEG 回退 | 不提供（无 FFmpeg） | 内置 FFmpeg |
| HLS / RTMP / SRT 推流 | 不提供（无 FFmpeg） | 内置 FFmpeg |
| 双镜头切换、暂停/续播、HUD、截图、托盘 | 有 | 有 |
| UI 窗口/解码依赖 | Windows 自带 Edge (Chromium/WebCodecs) | 无，全部内置 |
| 单文件大小 | 约 16 MB | 约 247 MB |

## 命令行参数（单文件版）

```powershell
.\BambuMonitor.exe --port 8770              # 默认 127.0.0.1:8770，托盘 + 系统Edge应用窗口
.\BambuMonitor.exe --no-browser             # 只启动服务和托盘
.\BambuMonitor.exe --demo --port 8779 --no-browser   # 离线演示（合成MJPEG，不打开真实相机）
.\BambuMonitor.exe --no-tray                # 不显示托盘图标（调试/自动化；退出需任务管理器）
.\BambuMonitor.exe --exit-on-close            # 关闭窗口即完全退出（默认关窗驻留托盘，右键退出）
.\BambuMonitor.exe --isolated-browser          # 不复用系统Edge profile，使用独立 user-data-dir
.\BambuMonitor.exe --host 0.0.0.0 --port 8770
```

## 故障排查

- **托盘图标看不到**：查看右下角 `^` 折叠区；日志在 `%LOCALAPPDATA%\BambuDeckMonitor\configured\bambu-monitor.log`（已配置版）或 `...\clean\bambu-monitor.log`（无凭据版）。
- **提示浏览器不支持 WebCodecs**：需要 Windows 10/11 的 Chromium 版 Edge（或新版 Chrome）；旧系统请安装 Edge，或改用 v3.11.0 全依赖单文件版。
- **点播放一直“本机解码中”**：确认打印机已开启“局域网模式实况”，且没有别的端占用实况（Studio/Handy 等）；看日志里是否有 RTSPS 认证错误。若固件返回 H.264 之外的编码，极简版不支持。
- **SmartScreen / 未签名**：本地构建程序可能触发；选“更多信息 → 仍要运行”。极简版没有 Chromium/FFmpeg，无需额外的 VC++ 媒体组件；Python 运行时依赖的通用 VC++ 运行库通常 Windows 10/11 已带。
- **想使用 HLS / 兼容 MJPEG**：请用 v3.11.0 的全依赖单文件或 45 MiB 精简单文件（都在上一版归档 `归档/BambuMonitor-v3.11.0/`）。

- **想关闭窗口就彻底退出？** v3.14.2 起默认关窗驻留托盘（右键「退出 BambuMonitor」才彻底退出）；启动时加 `--exit-on-close` 可恢复“关窗即完全退出”。若托盘图标看不到，检查右下角 `^` 折叠区。
- **无凭据版仍打开我的打印机？** v3.12.0 及更早版本共享 `%LOCALAPPDATA%\BambuDeckMonitor\config.json`，以前运行过已配置版会留下真实配置；v3.14.2 起 clean/configured 使用独立档案目录，此问题已修复。若仍用旧 exe，请删除旧的共享根 `%LOCALAPPDATA%\BambuDeckMonitor\config.json` 并使用 v3.14.2。

## 开源/第三方说明

- **Bambu Deck 极简相机实现**：`bambu_deck/rtsp_live.py` 是新增的纯 Python（标准库）RTSPS Digest 客户端 + RFC 6184 H.264 RTP 解包器，约 16 KB，无第三方依赖；输入打印机 RTSPS 原始 H.264。
- **浏览器/解码器**：不随极简版分发任何浏览器或播放器；复用 Windows 已安装的 Chromium 内核（Edge/Chrome）的 **WebCodecs** 标准 API 解码 H.264，渲染到 canvas。Chromium 是开源项目。
- **FFmpeg**：极简版**不含也不调用** FFmpeg。完整版用 FFmpeg 5.1.1 gyan.dev essentials，许可见完整包内 THIRD-PARTY-NOTICES。
- 单文件启动器为系统自带 .NET Framework 编译的 8 KB C# 程序（windows/launcher/launcher.cs），首次展开缓存的 onedir Python 运行时；托盘为纯 ctypes Win32 Shell_NotifyIcon，不分发 pystray/Pillow。

## 为开发重新构建

Windows x64 + Python 3.12：

```powershell
python -m pip install pyinstaller pystray pillow
python windows\build_cached.py          # 一键：编译 C# 启动器 + onedir 运行时 + 两个 --cached 单文件 exe
# 旧 onefile 模式仍可用：python windows\build_windows.py
# 极简单文件（无浏览器/FFmpeg；私有版带 config）
python windows\make_single_exe.py --lean --config config.json --output windows\out\BambuMonitor-lean-configured.exe
python windows\make_single_exe.py --lean --output windows\out\BambuMonitor-lean-clean.exe
# 全依赖/精简单文件仍可由 package_windows.py + make_single_exe.py（不带 --lean）生成（见 v3.11.0 归档）
```

`make_single_exe.py --cached` 把压缩的 onedir 运行时 + `lean.flag` + 可选 `config.json` 追加到 8 KB C# 启动器末尾并带 64B footer；首次启动校验并解压缓存到 LocalAppData，之后跳过自解压直接启动缓存程序，设置原生模式。基础 C# 启动器 8,192 B（纯 .NET Framework 4.x，无控制台）；已配置版 10,399,697 B（SHA-256 46497e660839efca2ecf9bea374f76e3fdbbfdc2991a82ac7187218373f4480c）；无凭据版 10,399,428 B（SHA-256 62d638c6011cef7a5f7cde6703a9015ec0f59403b571bac86bff206deb023a49）。工作目录 `windows\build\`、`windows\out\` 为临时输出。
