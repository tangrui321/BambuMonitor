# Bambu Deck · NAS 部署指南（v3.18.0）

> **日志停在 `#3 resolve image config for docker-image://docker.io/docker/dockerfile:1`？** 这是 Dockerfile 顶部的 `# syntax=docker/dockerfile:1` 让 BuildKit 先去 Docker Hub 拉“Dockerfile 前端镜像”，与你的应用无关，国内网络容易卡住。现已删除该指令，只用 Docker 内置前端，不再需要 `docker/dockerfile:1`。覆盖新 `Dockerfile` 后重建即可。
>
> **报 `docker.fnnas.com ... 401 Unauthorized`？** 这是 NAS Docker 的 registry-mirror（飞牛 `docker.fnnas.com`）拉官方 `docker.io/library/python:3.13-slim-bookworm` 时认证失败，不是代码问题。旧版 compose 一直通过 `docker.m.daocloud.io/library/python:3.13-slim-bookworm` 构建/命中本地缓存；现已恢复该引用。`pull_policy: build` 仍保留，应用镜像只在本地构建。
>
> 先执行 `docker images`，用本地已经有的镜像作基础可完全避开网络，例如旧版留下的 `bambu-monitor:local` 或 `docker.m.daocloud.io/library/python:3.13-slim-bookworm`：`BAMBU_BASE_IMAGE=本地已有镜像:标签 docker compose build --progress=plain`。不要再给 Docker 配返回 401 的 docker.fnnas.com 镜像源。
>
> 1. `Ctrl+C` 中止后把新包里的三个 `docker-compose*.yml` 覆盖到 NAS 项目目录（旧 compose 的守护镜像地址是主要嫌疑）。
> 2. 查看本机已有基础镜像：`docker images`。若已有 `python:3.13-slim-bookworm`，直接 `docker compose build --progress=plain`（不需要联网拉基础镜像）。
> 3. 如拉基础镜像慢，给 Docker 配可用的 registry-mirrors，或临时指定你确认能拉动的镜像源：`BAMBU_BASE_IMAGE=你的可达镜像/python:3.13-slim-bookworm docker compose build --progress=plain`。不要同时运行 `docker compose pull`——本应用没有 Docker Hub 官方预构建镜像可拉。
> 4. 只用 `docker compose up -d --build --force-recreate`；若日志停在 apt，请检查容器 DNS/网关（不是应用启动失败），或在可达网络重试。
>
> **默认且唯一的界面：**本版 `/` 是参考官方 Bambu Studio 设备面板的中性浅色＋拓竹绿的现代控制台；`/modern` 是同一页面的兼容别名。旧 F101/绿黑原版监控台与全量遥测界面已删除。

>
> v3 **只需要局域网**：不登录拓竹账号、不需要公网、不携带任何云 Token。部署包内没有真实访问码，首次启动由你在界面填入；旧版 v2 私有配置会在首次启动自动迁移为 v3（只留 `features + printers`）。

## 1. 先确认三件事

1. NAS 与打印机在同一局域网，NAS 能访问打印机 IPv4。
2. 打印机屏幕打开 **LAN / 仅局域网模式**。H3C / 新版固件如需本地相机，还要打开 **局域网模式实况（LAN Only Liveview）**。
3. 已取得打印机序列号和访问码（设置 → 仅局域网）。

```bash
ping -c 2 192.168.31.170
# NAS 有 Docker 与 Docker Compose v2 插件：
docker --version && docker compose version
```

不需要在 NAS 上开公网、不需要端口映射到路由器、不需要手机号/邮箱。

## 2. 发布包内容与解压要求

上传并解压 `bambu-monitor-nas.zip` 到一个共享文件夹，例如 `/volume1/docker/bambu-monitor`。解压后应**直接看到**：

```text
Dockerfile   docker-compose.yml   bambu_monitor.py   bambu_deck/   web/   config/config.example.json
```

如果外面多套了一层同名目录，Container Manager 的「项目路径」要选到内层能看到 `Dockerfile` 的那一层。发布 zip 不含真实 `config.json`；首次添加打印机时程序会自动创建，也可先复制：

```bash
cp config/config.example.json config/config.json
```

```json
{
  "version": 3,
  "features": { "camera": true, "control": true },
  "printers": []
}
```

**凭据只在 `config/config.json` / 本机私有配置中，不随发布包分发，也不要提交仓库或截图分享。** 在 POSIX 上保存时会尽量设为 `0600`。

## 3. 用 Docker Compose 启动（推荐）

```bash
cd /volume1/docker/bambu-monitor      # 按 NAS 实际共享目录替换
docker compose up -d --build
docker compose ps
docker compose logs -f --tail=100
```

打开 `http://NAS的局域网IP:8770/` →「接入打印机」。输入 IP、序列号、访问码即可；随后把手机、电脑或 OBS 加到同一局域网访问。

### 群晖 Synology Container Manager

1. File Station 上传 zip，在目标共享文件夹中解压，确认项目目录直接含 `Dockerfile`。
2. Container Manager → **项目 → 新增** → 来源选「使用现有的 docker-compose.yml」→ 路径选该目录。
3. 构建并启动，访问 `http://NAS-IP:8770/`。
4. 建议在套件防火墙只允许可信局域网访问 8770/TCP；**不要做公网反向代理**（本项目按需求不设登录）。

### 威联通 QNAP Container Station

1. File Station 解压到如 `share/Container/bambu-monitor`，目录内直接有 `Dockerfile`。
2. Container Station → 应用程序 / 项目 → 新增 → 选择该目录的 compose → 构建启动。
3. 访问 `http://NAS-IP:8770/`。

### 命令行常用操作

```bash
docker compose restart               # 重启
docker compose down                  # 停止并删除容器（私有 config 挂载在宿主机，不会丢）
docker compose up -d --build         # 更新源码后重建
docker compose logs --tail=200       # 排错
```

## 4. 部署拓扑与 compose 变体

| 文件 | 适用 |
| --- | --- |
| `docker-compose.yml` | 默认 bridge，映射 `8770:8770`，最通用；出站连打印机 8883/322 不受影响。SSDP 组播不能从 bridge 自动发现时直接手动填 IP，或设 `BAMBU_SCAN_NETS` |
| `docker-compose.host.yml` | NAS 支持 host 网络时使用；SSDP 自动发现更完整，无需端口映射 |
| `docker-compose.vaapi.yml` | 仅当确认 NAS 有 `/dev/dri/renderD128` 且内核/驱动可初始化 VAAPI 时尝试；默认软解/自动回退更稳 |

Dockerfile 基于 `python:3.13-slim-bookworm`，使用 apt 安装 `ffmpeg`（Debian 版含 `libx264`）与 ca-certificates；运行时**不需要 pip / npm install**，不访问拓竹云。compose 里保留可改国内镜像的参数（`BASE_IMAGE`、`APT_MIRROR`）；拉不动见日志换可用镜像源。ffmpeg 装不上时后端仍能启动监控，但 RTSPS 相机与 HLS 不可用，界面会明确说明。

## 5. 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `BAMBU_HOST` | 本机 `127.0.0.1`；镜像 `0.0.0.0` | 监听地址。局域网访问只能由你显式开放 |
| `BAMBU_PORT` | `8770` | HTTP/直播端口 |
| `BAMBU_CONFIG` | 镜像 `/config/config.json` | 私有配置路径 |
| `BAMBU_LOG` | `/config/bambu-monitor.log` | 日志（>2MB 时轮转一份 .1） |
| `BAMBU_LIVE_DIR` | 系统临时目录 `/tmp/bambu-deck-live` | HLS 分片临时目录；每台设备一个子目录，启动/停止时清理重建，无需持久卷 |
| `BAMBU_CAMERA_WIDTH` | `1920` | **仅兼容 MJPEG 模式**：NAS 解码输出宽度上限1920（640–1920）；超过上游时只是放大。v3.7 默认原始直通不在 NAS 缩放 |
| `BAMBU_CAMERA_QUALITY` | `2` | **仅兼容 MJPEG**：JPEG `-q:v` 2–15，2 为最高质量。原始直通只做 `-c:v copy`，不受该项影响 |
| `BAMBU_HWACCEL` | `auto`（compose 默认 `none`） | `auto / vaapi / d3d11va / none`；硬解失败自动回退 CPU |
| `BAMBU_VAAPI_DEVICE` | `/dev/dri/renderD128` | VAAPI 渲染节点 |
| `BAMBU_FFMPEG` | 自动查找 | 手动指定 ffmpeg；容器也检查 `/opt/ffmpeg/ffmpeg` 与 PATH |
| `BAMBU_LIVE_FPS` | `15` | HLS / 直推帧率 5–30 |
| `BAMBU_LIVE_BITRATE_KBPS` | `2500` | H.264 目标码率 400–12000 kbps |
| `BAMBU_SCAN_NETS` | 自动带已知 IP 网段 | bridge 下额外扫描的 /24 前缀，逗号分隔，如 `192.168.31` |

## 6. 首次接入与从 v2 升级

### 全新接入

UI「接入打印机」可手动填写，或先扫描。Docker bridge 下 SSDP 常不可达是正常网络隔离：设 `BAMBU_SCAN_NETS` 或直接手动输入。扫描只读取公告/端口，不写打印机。添加后状态应在一两秒内从「正在连接」变「已连接」，真实 H3C 会开始高频 `push_status`；首次请求 `get_version` 获取机型/固件。

### v2 私有配置迁移

旧版 `config/config.json` 可能含 `cloud`、Token、云端设备列表。v3 启动时读取本机 `printers`（以及仅带 IP+访问码的旧 `cloud.lan` 绑定）作为局域网设备，写回新格式：

```json
{ "version": 3, "features": { "camera": true, "control": true }, "printers": [ { "name": "…", "ip": "…", "serial": "…", "access_code": "…", "model": "H3C" } ] }
```

写回后云端字段 **从磁盘消失**；旧文件建议自行安全备份/销毁。v2 的 `modules.control/camera` 若存在会映射成 v3 `features`，默认两者开启。**不要把迁移后的私有 `config.json` 发到群里或打包给别人。**

升级 v2 Docker：将旧私有 `config` 目录保留挂载，替换新代码（`bambu_monitor.py`、`bambu_deck/`、`web/`、`Dockerfile`）后 `docker compose up -d --build`。首次日志会看到「配置已迁移为 v3」。之后只读状态 API 不再出现账号/Token/访问码。

## 7. 相机、HLS 与端口

- 入站只需要访问 `8770/tcp`（网页 + MJPEG + HLS 全部走同一 HTTP 端口）。
- 出站 NAS/容器 → 打印机：`8883/tcp`（MQTT/TLS，必须）、`322/tcp`（H3C 等 RTSPS 相机）、旧 P1/A1 为 `6000/tcp`（TLS JPEG）。不需要 990/FTP，v3 已移除文件功能。
- 相机**按需**：有人看总览或开启 HLS/推流时才启动 ffmpeg，页面关闭/停止输出后约 4–6 秒释放。NAS 空闲时不会常驻转码。
- H3C 相机同一时刻只允许一路拉流。本项目页面的多个连接、HLS、RTMP/SRT 转发都复用后端同一帧缓冲；但若 Windows 的 Bambu Studio 或手机 App 正在看相机，NAS 可能拿不到，关掉其它端的实时预览即可。界面会区分机密/占用/未开启实况。
- v3.7 首页首选原始 H.264 直通，由用户端浏览器解码，NAS CPU占用低；若客户端太旧可点相机右上角切到兼容 MJPEG。兼容 MJPEG 若需更低 CPU/带宽可降 `BAMBU_CAMERA_WIDTH=1280`、`BAMBU_CAMERA_QUALITY=5`。Linux 硬解只建议实测 `/dev/dri` 与驱动后启用。
- **v3.8 起不自动播放**：首次打开/切换设备显示中央播放键，点击后才开始拉流；播放时右侧叠加打印进度、喷嘴与热床当前温度，左下暂停（保留末帧并停止拉流），中央播放键继续；右下可保存当前帧PNG或全屏。离线DEMO也需要手动点击播放。
- HLS 直播为额外 H.264 编码，默认 1280 宽、15fps、2.5Mbps、2 秒分片；只在直播输出启用时消耗 CPU。不直播时关掉开关即可。

## 8. 验证部署

```bash
# 健康（无敏感信息）
curl -s http://127.0.0.1:8770/api/health

# 状态：connected / report_age / status / camera
curl -s http://127.0.0.1:8770/api/state | python -m json.tool | head -60

# 归一化实时状态（原始 JSON 不再通过 API 暴露）
curl -s "http://127.0.0.1:8770/api/state" | python -m json.tool > state.json

# 开启 HLS 后验证播放列表
curl -I "http://NAS-IP:8770/api/live/hls/你的序列号/index.m3u8"
```

容器内排查：

```bash
docker exec -it bambu-monitor sh
python -V
ffmpeg -version | head -1
ffmpeg -hide_banner -encoders | grep libx264
ls -la /config
```

## 9. 常见问题

| 现象 | 原因与处理 |
| --- | --- |
| `open Dockerfile: no such file` | 项目路径没选到直接含 Dockerfile 的目录，或多解压了一层 |
| `Client.Timeout exceeded` 拉镜像 | 国内访问 Docker Hub 超时；改 compose `BASE_IMAGE` 为可用镜像加速，或给 Docker 配 registry-mirrors |
| UI 能开但一直「正在连接」 | 看日志/状态 `message`；核对 IP 与访问码、NAS 与打印机同网段、访客 Wi-Fi 隔离/AP 隔离、NAS 防火墙出站 8883 |
| 访问码错误 | 访问码可能在打印机重启/重置后变化；设置里移除设备再重新添加，日志不会打印访问码 |
| 相机 15 秒无画面 | Studio/手机 App 正在占相机、未开 LAN Only Liveview、NAS 到 322 不通；关闭其它预览再看 |
| 相机被占用/中途断开 | H3C 只允许一路；v3 的多个客户端共享解码，但无法绕过固件与其它 App 的独占 |
| 相机正常，HLS 按钮不可用 | ffmpeg 缺失或没有 libx264；重建镜像或在 `BAMBU_FFMPEG` 指向完整版 |
| HLS 页面加载慢/延迟数秒 | HLS 为分片直播，正常约 4–8 秒；实时监看优先用应用内 MJPEG。降低 `BAMBU_LIVE_FPS/码率` 可减负但不会变成零延迟 |
| 局域网扫描为空（Docker） | bridge 不转发 SSDP。直接手动填 IP；或设 `BAMBU_SCAN_NETS`；或用 host compose |
| 打印中温度/风速按钮灰 | 有意联锁：仅空闲/完成/失败状态允许热管理与手动风速；打印中仍可开关舱灯、暂停/继续/停止、速度 |
| 设置了但回执 rejected | 固件拒绝该原生命令；把固件版本、遥测 JSON 脱敏片段、控制回执反馈，不要绕过范围校验 |
| 忘记 NAS 控制台暴露范围 | 无登录，只给可信局域网；不要公网映射。可随时在设置关闭「允许控制」变为只读 |
| 升级后旧 exe 还在 | v3 已删除旧 `BambuMonitor.exe`；请用源码或 Docker，不再分发带云端/运动控制的 v2 二进制 |
| RTMP/SRT 地址 | 只接受 `rtmp://`、`rtmps://`、`srt://`；密钥只保存在内存，日志/状态脱敏；重启后需重新输入。未有真实目的地时不宣称平台开播成功 |

更多直播步骤见 **[VIDEO-TUTORIAL.md](VIDEO-TUTORIAL.md)**。
