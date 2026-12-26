# 从官方虚拟摄像头到 NAS 直播 · 图文接入教程

> 适用：Bambu Deck v3.14.2。官方资料：[Bambu Lab Wiki · Bambu Lab 打印机的直播功能](https://wiki.bambulab.com/zh/software/bambu-studio/virtual-camera)。本篇先说明官方桌面路径，再给出在 NAS 上**不依赖 Bambu Studio 常驻**的等价实现。应用内打开 `http://NAS-IP:8770/tutorial` 可看同款速查版。

![Bambu Deck 直播输出页（离线演示）](web/screenshots/live.png)

## 1. 先分清三种“直播”

| 名称 | 作用 | 谁提供 |
| --- | --- | --- |
| **NAS 视频接口** | 把打印舱相机变成 OBS/VLC/直播软件能读的标准地址 | 本项目：HLS、MJPEG、可选 RTMP/SRT 转发 |
| **OBS Virtual Camera** | 把 OBS 里合成好的画面伪装成一个摄像头，供直播姬等软件添加 | OBS Studio；首次需安装其虚拟摄像机组件 |
| **直播平台开播** | 将编码后的音视频推到平台服务器 | 哔哩哔哩直播姬 / OBS 推流等；本项目不登录平台账号 |

因此“在 NAS 上开启直播输出”后，你得到的是一个标准拉流地址；最常见、最稳的路线是 **Bambu Deck → OBS 媒体源 → OBS 虚拟摄像机 → 直播软件**。这与官方教程的后半段完全一致。若平台直接提供 RTMP/SRT 推流地址，才可跳过 OBS，用本项目的 DIRECT RELAY。

## 2. 官方方案：Bambu Studio + OBS（Windows / macOS 桌面）

以下是拓竹官方 Wiki 的流程整理，适用于除 **P1 系列、A1 系列、A2L** 外的机型；H3C 官方机型配置已启用 `virtual_camera`。

1. 打开 Bambu Studio → 顶部 **设备** → 选择要直播的打印机 → 点击 **设置** → 开启 **直播**。
2. 第一次使用会提示安装虚拟摄像头工具包，点确认。安装后在 Studio 配置文件夹的 `cameratools` 里出现 `ffmpeg.sdp`；摄像头图标亮红灯表示虚拟摄像机开始工作。官方限定同时只支持单个虚拟摄像机，切换另一台会停掉上一路。
3. 安装并打开 [OBS Studio](https://obsproject.com/)。在场景中 **来源 + → 媒体源** → 新建并命名。
4. 打开媒体源属性：**取消勾选「本地文件」**；「输入」填本机 `ffmpeg.sdp` 的完整路径：
   - Windows：`C:/Users/<你的电脑用户名>/AppData/Roaming/BambuStudio/cameratools/ffmpeg.sdp`
   - macOS：`/Users/<你的用户名>/Library/Application Support/BambuStudio/cameratools/ffmpeg.sdp`
5. 在 **FFmpeg 选项** 填 `protocol_whitelist=file,udp,rtp`（英文标点）。确定后等 3–5 秒出现舱内画面。
6. OBS 控件/工具 → **虚拟摄像机 → 启动**。
7. 打开哔哩哔哩直播姬 → 直播素材/来源 → **第三方推流** → 一键添加虚拟摄像机 → 摄像头选择 **OBS Virtual Camera** → 开始直播。其它直播软件同理选择该虚拟摄像头即可。

> 官方说明的核心依据：Studio 自带 ffmpeg 会把相机流写成本地 RTP/UDP，`ffmpeg.sdp` 只是本地描述文件，所以 OBS 必须获得读本地文件、UDP、RTP 的白名单权限。它只适用于装有桌面 Studio 的电脑，且需要 Studio 保持运行。

## 3. NAS 方案：Bambu Deck 直接给 OBS 标准 HLS

### 3.1 为什么改成本项目的 HLS

NAS 上通常没有桌面 Studio，也无法让远程 OBS 读取 NAS 上的本地 `ffmpeg.sdp`。Bambu Deck 已从打印机拉到局域网 RTSPS（H3C 为 322 端口）并解码成共享 MJPEG 帧；开启直播输出时，再把这组帧实时编码为 **H.264 / MPEG-TS 分片 + HLS 播放列表**，通过 HTTP 提供。OBS 媒体源原生支持远端 HLS URL，因此只替换“视频从哪来”，不需要在直播电脑上装 Studio。

```text
Bambu Studio 官方：打印机 → Studio 直播 → ffmpeg.sdp(RTP/UDP) ↘
                                                         OBS 媒体源 → OBS Virtual Camera → 直播姬
Bambu Deck NAS：打印机 → Deck(H.264/HLS over HTTP)      ↗
```

### 3.2 操作步骤

1. 确认 Bambu Deck 的「总览」能看到实时画面；H3C 需已在打印机开启 LAN Only Liveview。
2. 进入左侧 **直播输出**。若按钮灰，检查页面底部/设置是否关闭了相机，或 ffmpeg 是否缺少 libx264。
3. 点 **开启 HLS 直播输出**。状态先变“正在准备”，通常 2–4 秒变 **正在直播 · H.264 / HLS**，右上角 ON AIR，播放列表“已就绪”。
4. 点 HLS 地址右侧复制按钮，得到类似：
   ```text
   http://192.168.31.100:8770/api/live/hls/32XC9B06B6B0700699/index.m3u8
   ```
   其中 `192.168.31.100` 必须是 **OBS 所在电脑能访问到的 NAS 地址**。如果你是在 NAS 本机用 `127.0.0.1` 打开界面，需手动把主机换成 NAS 的 LAN IP；端口以 compose 映射为准。
5. 在 OBS 所在电脑安装 OBS Studio（含 Virtual Camera 组件），添加 **媒体源**：
   - 取消「本地文件」；
   - 「输入」粘贴 HLS URL；
   - 可勾选「重新连接媒体源」，网络抖动时 OBS 自动重试；
   - 不填 FFmpeg 白名单也可以；若旧版 OBS 对本地策略有拦截，FFmpeg 选项可试 `protocol_whitelist=file,http,https,tcp,tls,crypto`。这是本地 OBS 侧选项，与 NAS 无关。
   - 确认后等约 3–6 秒出画（首次还包含 NAS 启动编码器的 2–4 秒）。
6. OBS 弹出/控制器中 **启动虚拟摄像机**。Windows 首次会安装虚拟摄像头驱动；macOS 可能需要在系统隐私中允许 OBS。
7. 打开哔哩哔哩直播姬 → **第三方推流 / 添加直播素材 → 虚拟摄像机 → OBS Virtual Camera**。OBS 画面里就是打印机舱内实时画面，之后按 OBS 正常流程在直播姬推流开播。想加自己的摄像头、标题、贴纸，都可在 OBS 场景中自行叠加。
8. 结束直播：先停直播软件/OBS 虚拟摄像机，再回 Bambu Deck 点 **停止直播输出**。停止后相机若无人观看，约 4–6 秒释放。

### 3.3 接口地址速查

| 输出 | 地址 | 典型用途 |
| --- | --- | --- |
| HLS 拉流 | `http://NAS-IP:8770/api/live/hls/<序列号>/index.m3u8` | OBS 媒体源、VLC、支持 HLS 的播放器/导播软件 |
| MJPEG 拉流 | `http://NAS-IP:8770/api/camera/stream?serial=<序列号>` | 浏览器 `<img>` / 大屏 / VLC / 自制监控页；持续多帧分发给多个客户端 |
| 单帧快照 | `http://NAS-IP:8770/api/camera/frame?serial=<序列号>` | 缩略图、低频巡检、取当前 JPEG |
| RTMP/RTMPS/SRT 推送 | 在界面 DIRECT RELAY 输入目的地 URL，或 `POST /api/live/push` | 平台提供 ingest 地址时由 NAS 主动外发 |

- `index.m3u8` 首次被 GET 时也会按需启动 HLS，所以 OBS 在服务重启后重连会自动带起；也可先调用 `POST /api/live/start`。
- HLS 分片默认保留最近 6 个、每片约 2 秒，H.264 15fps、目标 2.5 Mbps；OBS 延迟通常数秒。应用内监控仍然是接近实时的 MJPEG。
- 若直播软件不支持直接输入 HLS/RTMP，只需要 OBS Virtual Camera 路线；几乎任何支持摄像头的软件都能选 OBS Virtual Camera。

## 4. DIRECT RELAY：直接推给 RTMP / RTMPS / SRT

适用：哔哩哔哩直播中控台/其它平台给了推流服务器和密钥；或局域网有 RTMP/SRT ingest 的直播软件/导播机。**OBS 默认不是 RTMP 接收服务器**，若要给 OBS 用，请走上一节 HLS + 虚拟摄像头。

1. 打开「直播输出」底部 **DIRECT RELAY**，整段粘贴平台提供的推流地址，例如 `rtmp://live-push…/live-bvc/<流密钥>` 或 `srt://host:9000?streamid=…`。
2. 点「开始转发」。底层仍从同一个相机帧缓冲读取 JPEG → ffmpeg libx264 → FLV(RTMP/RTMPS) 或 MPEG-TS(SRT) 外发。可与 HLS 同时开（分别占用编码 CPU）。
3. 状态显示「正在转发 → rtmp://host/app/•••••• · 已送入 N 帧」。**页面只显示脱敏地址；不写配置/日志；输入框提交成功后清空。**
4. 停止：界面「停止」按钮或 `POST /api/live/push/stop`。

注意与限制：只接受 `rtmp:// / rtmps:// / srt://`；拒绝 `http/file/concat` 等本地文件或其它协议。目标 URL 可能包含密钥，请勿在截图、录屏、日志中泄露；密钥在 ffmpeg 子进程参数里对同机管理员可见，这是本地进程的固有限制。本机没有真实平台目的地，**已验证 URL 校验/脱敏/单元测试与 HLS/编码器路径，没有声称真实 RTMP/SRT 平台已开播成功**；若平台要求特定编码参数（某些平台要求 1080p/30fps/特定 GOP），可用 OBS 推流并把它当作编码/音频/叠字主控。

## 5. 常见问题

| 现象 | 排查 |
| --- | --- |
| 按钮灰，提示 ffmpeg/缺 libx264 | 容器重建确保 Debian ffmpeg 安装成功；`ffmpeg -encoders \| grep libx264`；或 `BAMBU_FFMPEG` 指向带 libx264 的构建 |
| 点开启后变错误 | 看界面红色状态；多为相机无画面（被 Studio/手机占用、未开 LAN Only Liveview）。先让总览出画，再开直播 |
| OBS 黑屏/一直在缓冲 | URL 主机是否用了 `127.0.0.1` 而非 NAS LAN IP；端口映射；防火墙是否允许 OBS 电脑访问 NAS 8770；先在该电脑浏览器/ffprobe 打开 m3u8 |
| 报 SDP 或 protocol_whitelist 错误 | 那是官方 `ffmpeg.sdp` 本地文件路线的选项，不适用于本项目的 HTTP HLS URL；OBS 中请确认取消「本地文件」并粘贴的是 `http://…/index.m3u8` |
| 直播有延迟 | HLS 分片天然有数秒延迟；应用内实时看 MJPEG。不要同时让 Studio/手机占用相机 |
| OBS 有画面但直播姬黑屏 | 检查 OBS 是否已启动虚拟摄像机；直播姬摄像头选 OBS Virtual Camera；Windows 隐私/驱动、OBS 输出分辨率 |
| 直播姬要求声音 | 本项目只提供打印机相机的**视频**，不采集音频；在 OBS/直播姬中另加麦克风/桌面音频并混音 |
| 想同时多平台 | OBS 多路推流/多输出插件或Restream类服务，或在本项目同时开 HLS 给一个编码端；每多一路编码都会增加 NAS CPU |
| 停止后相机还亮一会儿 | 正常，按需释放有约 4–6 秒宽限；HLS 停止后等待编码器退出并回收临时目录 |

## 6. 实测记录与边界

- 合成演示：HLS 达到 live、播放列表滚动、多个 TS 分片、ffmpeg 可解码；自动化测试通过 HTTP 取 playlist/segment。
- 真实 H3C（fw 01.01.03.39）打印中：开启 HLS 后状态进入 live，生成 `#EXTM3U`；用 ffmpeg 探测真实分片为 **H.264 Constrained Baseline, yuv420p, 1280×822, 15 fps, 2.00 s, 约 3.2 Mbps**；停止后 viewer 释放、相机回到空闲。
- 官方 Wiki 的桌面 Studio 流程为公开资料整理；本项目不捆绑也不冒充 Bambu Studio 虚拟摄像机驱动。要在直播姬看到摄像头，仍需在运行 OBS 的电脑安装 OBS 及其 Virtual Camera。Bambu Deck 只负责把打印机画面变成标准、局域网可访问的视频接口。
