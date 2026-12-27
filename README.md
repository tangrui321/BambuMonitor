# BambuMonitor（Bambu Deck · 纯局域网 H3C 打印舱监控台）

本仓库包含 **BambuMonitor v3.19.6**（当前推荐，Rust 后端秒开版）的源代码、使用文档与历史发行版本说明。

**关键词 / Keywords**：拓竹、Bambu Lab、Bambulab、H3C、3D 打印机监控、打印舱实时画面、局域网监控、免云 / LAN Only、RTSPS、H.264、WebCodecs、MQTT、温控、风速、舱灯、AMS 3H 耗材管理、OBS 直播、HLS、NAS / Docker、Windows 秒开单文件、Rust 后端、KSDIY F101 拓展屏；`bambu-lab` `bambulab` `3d-printer` `3d-printing` `printer-monitor` `lan-only` `mqtt` `rtsps` `h264` `hls` `obs` `ams` `webcodecs` `rust` `docker` `nas` `windows` `no-cloud`

- 源码与运行说明：[tools/bambu-monitor/README.md](tools/bambu-monitor/README.md)
- Windows 发行版说明：[tools/bambu-monitor/README-WINDOWS.md](tools/bambu-monitor/README-WINDOWS.md)
- NAS / Docker 部署：[tools/bambu-monitor/DEPLOY-NAS.md](tools/bambu-monitor/DEPLOY-NAS.md)
- API 参考：[tools/bambu-monitor/API.md](tools/bambu-monitor/API.md)
- 直播教程：[tools/bambu-monitor/VIDEO-TUTORIAL.md](tools/bambu-monitor/VIDEO-TUTORIAL.md)
- 项目依赖说明：[DEPENDENCIES.md](DEPENDENCIES.md)
- 第三方组件与许可：[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)

> 隐私说明：本仓库及 GitHub Releases 仅收录**无凭据**版本；本机 `config.json`（含打印机序列号与局域网访问码）、`归档/` 中标注「本机已配置」「完整部署包」的私有包均不上传。

## 实机截图（已脱敏）

以下截图来自本机 H3C 实机运行，已移除真实设备名、局域网 IP 与序列号（替换为 `3DP-32X-***`、`192.168.x.x`、`DEMO_SERIAL`）：

| 总览 | 控制中心 | 直播输出 |
| --- | --- | --- |
| ![总览](tools/bambu-monitor/web/screenshots/real-overview.png) | ![控制中心](tools/bambu-monitor/web/screenshots/real-control-center.png) | ![直播输出](tools/bambu-monitor/web/screenshots/real-broadcast.png) |

## 基于哪些项目开发 / 致谢

本项目是独立第三方局域网 Web 控制台，**主要参考以下两个开源项目**：

| 主要参考项目 | 链接 | 许可 | 在本项目中的用途 |
| --- | --- | --- | --- |
| **Kevincoooool/KSDIY-F101**（开源全志 F101S3 触摸屏开发板与拓竹无线屏应用） | https://github.com/Kevincoooool/KSDIY-F101 | 仓库未声明 LICENSE | 本地原始目录 `KSDIY-F101-master` 即来自该项目；v3.1–v3.3 参考其 F101 拓展屏/网页风格，v3.4 起旧界面已删除 |
| **ou0826/bambu-monitor**（拓竹打印机 Windows 桌面监控） | https://github.com/ou0826/bambu-monitor | MIT | 局域网直连 MQTT 状态/通知/控制等设计参考；本项目独立重写为纯局域网 Web 控制台，非其代码复制 |

其余协议、界面与运行时参考来源：

| 来源 | 链接 | 在本项目中的用途 |
| --- | --- | --- |
| Bambu Lab 官方 Wiki · 直播功能 | https://wiki.bambulab.com/zh/software/bambu-studio/virtual-camera | 官方虚拟摄像头直播链路（RTP/UDP → OBS → 虚拟摄像机）参考 |
| BambuStudio 官方开源代码 | https://github.com/bambulab/BambuStudio | 对照 `DeviceCore/DevFan.*`、`DevChamber*`、`DevLamp*`、`DevNozzleRackCtrl.cpp`、`DeviceManager.cpp`、`resources/printers/N10.json` 等协议常量与命令用法 |
| greghesp/ha-bambulab | https://github.com/greghesp/ha-bambulab | Bambu 局域网 MQTT 协议与状态字段交叉参考 |
| maziggy/bambuddy（PR #3490） | https://github.com/maziggy/bambuddy/pull/3490 | H3C 实机验证贡献：airduct 五路、AMS 3H 九槽、九热端与 `ams_change_filament` 直连齿条载荷编码（本项目独立重新实现） |
| tbc0309/xTouch-CN（上游 xTouch） | https://github.com/tbc0309/xTouch-CN · https://github.com/xperiments-in/xtouch | 参考 `device.h` / `mqtt.h` / `protocol_telemetry.h` 的新协议命令用法；未复制其 GPL 代码或界面素材 |
| Chrome for Testing / Chromium（全依赖发行包内） | https://googlechromelabs.github.io/chrome-for-testing/ | v3.10.0–v3.11.0 全依赖版内置浏览器内核 |
| FFmpeg（gyan.dev essentials 构建，含 libx264） | https://www.gyan.dev/ffmpeg/builds/ · https://ffmpeg.org/ | v3.7–v3.11 原始 H.264 直通 / MJPEG / HLS 服务端处理；v3.12.2 极简版不再内置 |
| Python、PyInstaller、pystray、Pillow | https://www.python.org/ · https://pyinstaller.org/ · https://github.com/moses-palmer/pystray · https://python-pillow.org/ | 后端运行与 Windows 单文件打包、系统托盘 |

详细致谢与能力边界见 [tools/bambu-monitor/README.md](tools/bambu-monitor/README.md#协议依据致谢与边界)。

## 60 秒预览

```bash
cd tools/bambu-monitor
python bambu_monitor.py --demo --port 8770 --no-browser
# 打开 http://127.0.0.1:8770/
```

运行测试：

```bash
cd tools/bambu-monitor
python -m unittest discover -s tests -v
```
