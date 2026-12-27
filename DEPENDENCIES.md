# 项目依赖说明

> 适用版本：BambuMonitor / Bambu Deck **v3.19.3**。Python 版核心后端与 Web 控制台刻意保持**零第三方 Python 依赖**（仅用 Python 标准库 + 原生 HTML/CSS/JS，无 CDN）；v3.19.3 的 Windows 秒开版使用纯 Rust 后端 + 系统 Edge 应用窗口。第三方组件只出现在「Windows 托盘/打包」「媒体编解码」「Rust 重建」等可选环节。

## 一、按运行方式查看依赖

| 运行方式 | 必需依赖 | 可选依赖 | 说明 |
| --- | --- | --- | --- |
| 源码直接运行（`python bambu_monitor.py --demo`） | **Python 3.10+** | 无 | 后端、MQTT、RTSPS/H.264 解包、Web 服务全部标准库实现 |
| NAS / Docker（`docker compose up -d --build`） | Docker、基础镜像 `python:3.13-slim-bookworm`（可通过 `BAMBU_BASE_IMAGE` 覆盖） | `ffmpeg`（镜像内默认 apt 安装，含 `libx264`）、`i965-va-driver` / `libva-utils`（VAAPI 硬解） | 无 ffmpeg 时状态/温控仍可用，仅相机与 HLS 不可用；镜像构建自动配置国内 apt 镜像并可回退 Debian 官方源 |
| Windows 秒开版 exe（v3.19.3，当前推荐） | **Windows 10/11 自带 Edge 或已安装 Chrome**（`--app` 复用默认 profile 热启动；WebCodecs 解码 H.264） | `--native-ui` 纯 Rust 原生窗口模式无需浏览器；OBS（直播虚拟摄像头） | Rust 后端约 1.78 MB 单文件，内置 MQTT 3.1.1/TLS、RTSPS Digest + H.264 RTP、Win32 托盘；无第三方 Python 依赖 |
| Windows 极简单文件 exe（v3.12.1–v3.14.2） | **Windows 10/11 自带 Edge 或已安装 Chrome**（WebCodecs API + canvas 解码 H.264） | OBS（直播虚拟摄像头）、FFmpeg（仅兼容模式/HLS；极简版不内置也不调用） | 不内置 Chromium、不内置 FFmpeg；相机输入由纯 Python 标准库 `bambu_deck/rtsp_live.py` 实现 |
| 历史全依赖版（v3.10.0 / v3.11.0 归档） | 无（内置全部依赖） | — | 内置 Chrome for Testing 159 + FFmpeg 5.1.1，单文件可离线运行 |

## 二、Python 依赖明细

### 核心运行（必需）
**无第三方包**。仅使用 Python 标准库：`http.server`、`socket`、`ssl`、`threading`、`subprocess`、`ipaddress`、`urllib`、`zipfile`、`ctypes` 等。

### Windows 托盘与冻结版（按需）
| 包 | 用途 | 何时需要 |
| --- | --- | --- |
| `pystray` | 右下角系统托盘图标与右键菜单 | 仅 Windows 冻结版 / `--tray` 模式；`server.py` 中延迟导入，未安装时源码模式可正常运行 |
| `Pillow` (`PIL`) | 生成托盘图标位图 | 同上，配合 `pystray` 使用 |

安装命令（仅重建 Windows exe 或需要托盘功能时）：

```powershell
python -m pip install pystray pillow
```

### 构建 / 打包（仅开发者重建发行包需要）
| 工具 | 用途 |
| --- | --- |
| `pyinstaller` | 将 Python 运行时与源码打包为无控制台单文件 `BambuMonitor.exe`（`--onefile --windowed`） |
| Python 3.12（推荐，见 `README-WINDOWS.md`） | 与已发布 exe 一致的构建环境 |

```powershell
python -m pip install pyinstaller pystray pillow
python windows\build_windows.py
python windows\make_single_exe.py --lean --output windows\out\BambuMonitor-lean-clean.exe
```

### Rust 后端重建（仅 v3.19.3 开发者需要）
| 工具 | 用途 |
| --- | --- |
| Rust 1.101+（`cargo`） | 构建 `tools/bambu-monitor/rust/` 纯 Rust 后端（`windows/build_rust.py`） |
| Windows x64；GNU 目标需 `dlltool.exe`、`as.exe` | 脚本自动尝试本机 MinGW，否则需把 MinGW-w64 的 `bin` 加入 PATH |
| Cisco OpenH264 DLL（仅 `--native-ui` 首次原生播放时） | 不随包内置，首次按需从 Cisco 下载并校验 SHA-256 |

```powershell
python windows\build_rust.py
```

### 测试依赖
- 单元测试：`python -m unittest discover -s tests -v`（标准库，53 项，无需额外安装）
- 可选媒体集成测试：`BAMBU_RUN_MEDIA_TESTS=1 python -m unittest discover -s tests -v`，需要本机 `ffmpeg` 且含 `libx264` 编码器

## 三、外部运行时与系统组件

| 组件 | 用途 | 许可 / 来源 |
| --- | --- | --- |
| **Edge / Chrome（系统已安装）** | 显示监控台界面；v3.12.1+ 极简版用 WebCodecs 解码原始 H.264 | Chromium（BSD 风格），由操作系统/厂商提供，不随包分发 |
| **FFmpeg（可选）** | 兼容 MJPEG 转码、HLS 直播输出、RTMP/RTMPS/SRT 转发；需 `libx264` 编码器 | gyan.dev essentials 构建，GPLv3；https://www.gyan.dev/ffmpeg/builds/ |
| **Chrome for Testing 159（仅历史全依赖版）** | v3.10.0–v3.11.0 内置浏览器内核 | https://googlechromelabs.github.io/chrome-for-testing/ |
| **OBS（可选）** | 直播链路：HLS 媒体源 → OBS Virtual Camera → 直播软件 | https://obsproject.com/ |
| **Docker Engine（可选）** | NAS 容器部署 | https://www.docker.com/ |

## 四、网络与端口依赖

- **打印机侧**：仅需局域网访问 `ip:8883`（MQTT over TLS，`bblp` + 访问码）与 `ip:322`（RTSPS 原始 H.264）；无云端账号、无 Token、无外网请求。
- **本机服务**：默认 `127.0.0.1:8770`（仅本机可访问）；Docker 部署显式使用 `0.0.0.0:8770`，请勿映射到公网。
- **前端页面**：无外部 CDN、无第三方 JS/CSS 依赖，静态资源随源码或 exe 一起提供。

## 五、许可证与致谢

各第三方组件的版权与许可证见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)，主要参考项目与致谢见 [README.md](README.md#基于哪些项目开发--致谢)。
