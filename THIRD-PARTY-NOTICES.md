# 第三方组件与许可声明

本项目源码为独立实现，发行包（Releases）中可能包含以下第三方组件，其版权与许可归各自权利人所有：

## v3.10.0 Windows 全依赖包

- **Chrome for Testing 159.0.8154.112 (win64)** — Chromium BSD 风格许可，https://googlechromelabs.github.io/chrome-for-testing/
- **FFmpeg 5.1.1 essentials build (gyan.dev，含 libx264)** — GPLv3，https://www.gyan.dev/ffmpeg/builds/ ；https://ffmpeg.org/
- **Python 运行时 / PyInstaller / pystray / Pillow** — Python License / GPLv2 with bootloader exception / ISC / HPND

## v3.11.0 Windows 单文件全依赖与精简版

- **Chrome for Testing 159.0.8154.112 (win64)**（仅全依赖版内置，按发行说明裁剪非必要辅助 exe 与语言包）
- **FFmpeg 5.1.1 essentials build (gyan.dev，GPLv3，含 libx264)**
- **Python 运行时 / PyInstaller 打包框架**

## v3.12.1 Windows 极简单文件版

- 不内置浏览器引擎与 FFmpeg；界面借用 Windows 10/11 自带 Edge（或已安装的 Chrome）的 **WebCodecs** API/canvas，Chromium 由操作系统/厂商提供，不随本包再分发。
- 相机输入为本项目纯 Python 标准库实现的 RTSPS Digest 客户端 + H.264 RTP 解包器（`tools/bambu-monitor/bambu_deck/rtsp_live.py`）。
- **Python 运行时 / PyInstaller**：Python License（https://docs.python.org/3/license.html）、PyInstaller（GPLv2 with bootloader exception）。

## 协议与致谢

本项目参考的开源项目、官方文档与协议资料见 [README.md](README.md#基于哪些项目开发--致谢) 及 [tools/bambu-monitor/README.md](tools/bambu-monitor/README.md#协议依据致谢与边界)。
