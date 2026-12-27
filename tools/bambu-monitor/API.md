# Bambu Deck HTTP API · v3.18.0

Base URL：`http://NAS-IP:8770`（本机默认 `http://127.0.0.1:8770`）。所有 JSON 为 UTF-8。运行中打开 `/api/docs` 是可视化速查版。

> **局域网信任模型**：按需求无账号/无 Token。任何能访问该端口的 LAN 客户端都能读遥测、调用白名单控制；不要把 8770 暴露公网。写接口带同源校验：浏览器 `Origin` 必须匹配 `Host`，或调用方不带 `Origin`（curl/脚本）且不标 `Sec-Fetch-Site: cross-site`。访问码/Token/云凭据不会出现在响应中。

## 1. 只读接口

### `GET /api/health`

````json
{"ok":true,"version":"3.18.0","lan_only":true}
```

### `GET /api/state`

应用信息 + 每台打印机的完整界面状态。`Cache-Control: no-store`。

```bash
curl -s http://127.0.0.1:8770/api/state | jq .
```

````json
{
  "app": {
    "name": "Bambu Deck", "version": "3.18.0", "demo": false, "lan_only": true, "cloud": false,
    "features": {"camera": true, "control": true},
    "media": {"ffmpeg": true, "libx264": true}
  },
  "printers": [{
    "serial": "32X…", "name": "3DP-…", "ip": "192.168.31.170", "model": "H3C", "machine": "Bambu Lab H3C",
    "connected": true, "service_state": "connected", "message": "局域网直连", "report_age": 0.4,
    "camera": {"state": "streaming", "message": "实时画面", "seq": 28, "frames": 28, "width": 1280, "height": 822, "fps": 30.3, "decoder": "D3D11VA 硬解 · RTSPS", "viewers": 1},
    "live": {"enabled": true, "state": "live", "frames": 63, "playlist_ready": true, "fps": 15, "bitrate_kbps": 2500, "path": "/api/live/hls/…/index.m3u8"},
    "push": {"enabled": false, "state": "idle", "message": "未配置推流目标", "target": null},
    "telemetry": {"reports": 128, "bytes": 2260000, "last_bytes": 17645, "seq": 4, "age": 0.4, "fields": 1158, "sections": ["print", "info"]},
    "receipts": [{"sequence_id": "12", "action": "fan", "summary": "腔体循环风扇设为 60%", "state": "acked"}],
    "urls": {"stream": "/api/camera/stream?serial=…", "frame": "/api/camera/frame?serial=…", "hls": "/api/live/hls/…/index.m3u8"},
    "status": { "…": "见下" }
  }]
}
```

`status` 的稳定字段：

| 字段 | 说明 |
| --- | --- |
| `state` | `RUNNING / PAUSED / IDLE / FINISHED / FAILED / PREPARE / UNKNOWN` 等归一状态 |
| `progress` `remaining_minutes` `layer` `layers` `task` `gcode_file` `plate` | 任务进度/层数/文件名；任务名含固件替换字符时回退文件名 |
| `nozzle` `bed` `chamber` | 各 `{now,target}`，H3C 打包位域已解码；腔体恒存在（可上报时） |
| `speed_level` `speed_mag` `wifi` | 档位 1–4、倍率、dBm |
| `fans` | 键：`part / right_aux / exhaust / left_aux / chamber / heatbreak`（旧机型键不同）。每项 `key,label,index,percent,controllable,role,note`；H3C 仅 `right_aux(2), left_aux(10), chamber(15)` 可写 |
| `fan_mode` `native_fans` | 气流模式（0 冷却过滤 /1 加热内循环）；是否 airduct 原生 |
| `lights` | 每灯 `{node,label,mode,on,lit,controllable}`；仅真实上报的 `chamber_light` 可控 |
| `ams` | `units[{unit,name,slots[9],zones[]}]`、`active{unit,slot}`、`loaded_count`、`slot_count`、`external_spool` |
| `hotends` `active_hotend` `planned_nozzles` | H3C 九热端（挂载态/温度/类型/耗材代码/使用时间） |
| `hms` `hms_total` `print_error` `mc_error` `fail_reason` | 告警 |
| `fw` `modules` `storage` `device_type` | 固件/模块/存储等 |
| `capabilities` | `temperature,fan,light,ams_feed,liveview_switch,nozzle_max,bed_max,chamber_max,chamber_min_heat,thermal_unlocked,fan_channels,light_channels`。**控制可用性以这里和服务端实时校验为准，不要在前端自行假设** |
| `cameras` | `{current,current_key,options[{id,key,label,active}],switchable}`。H3C/P3C：id4=chamber 舱内摄像头、id5=birdseye 俯视摄像头；只有一路实况，切换命令见 `camera_switch` |

其它只读：`GET /api/printers`（仅序列号/名称/IP/型号，无访问码）；`GET /api/features`；`GET /api/discover?timeout=3.2`（SSDP + 必要时端口扫描，不认证不写入）。

## 2. 白名单控制

`POST /api/control`，`Content-Type: application/json`。成功返回 `200 {"ok":true,"sequence_id":"…","action":"…","summary":"…","count":1,"receipt_status":"sent"}`（离线演示 `"acked"`）。校验失败 `400 {"error":"中文原因"}`；功能停用 `403`；打印机不存在 `404`。`dry_run:true` 只构包不发送（仍做范围/状态校验，便于审计）。

公共字段：`serial` 必填；`action` 必填。序列号自增从 1 开始，字符串形式放进 MQTT `sequence_id`。

### `set_temp` · 温度目标

```json
{"serial":"32X…","action":"set_temp","channel":"nozzle","value":215}
→ {"print":{"sequence_id":"12","command":"set_nozzle_temp","extruder_index":0,"target_temp":215}}
```
```json
{"serial":"32X…","action":"set_temp","channel":"bed","value":60}
→ {"print":{"sequence_id":"13","command":"set_bed_temp","temp":60}}
```
```json
{"serial":"32X…","action":"set_temp","channel":"chamber","value":50}
→ {"print":{"sequence_id":"14","command":"set_ctt","ctt_val":50}}
```

- 仅 `capabilities.temperature=true`（H3C/P3C 平台）且 `thermal_unlocked=true`（状态 `IDLE/FINISHED/FAILED`）；打印/暂停/准备期间拒绝。
- `value` 必须是整数（JSON number；字符串、布尔、小数、NaN 拒绝）。喷嘴 `0–350`、热床 `0–120`、腔体只允许 `0` 或 `40–65`。0 表示关加热。喷嘴通道只作用于当前挂载热端（`extruder_index:0`），不切换工具。

### `fan` · 原生手动风速

```json
{"serial":"32X…","action":"fan","fan":"chamber","speed":60}
→ {"print":{"sequence_id":"15","command":"set_fan","fan_index":15,"speed":60}}
```

`fan` 仅 `right_aux`(index 2)、`left_aux`(10)、`chamber`(15)，且需该风扇此刻在遥测中上报并可写。`part` / `exhaust` / `heatbreak` 等自动风扇拒绝。`speed` 为 0–100 的整十数。与温控相同的空闲类状态联锁。

### `light` · 舱内照明

```json
{"serial":"32X…","action":"light","on":true}
→ {"system":{"sequence_id":"16","command":"ledctrl","led_node":"chamber_light","led_mode":"on","led_on_time":500,"led_off_time":500,"loop_times":1,"interval_time":1000}}
```

`on` 必须为布尔值。可在空闲或打印中开关（只要固件上报可控舱灯）；不提供 `work_light` / `heatbed_light` / 未上报灯的控制。

### `pause` / `resume` / `stop` · 任务

```json
{"serial":"32X…","action":"pause"}
→ {"print":{"sequence_id":"17","command":"pause"}}
```

`pause` 允许 `RUNNING/PREPARE`；`resume` 允许 `PAUSED/PAUSING`；`stop` 允许 `RUNNING/PAUSED/PAUSING/PREPARE`。`stop` 不可恢复；UI 强制确认，脚本调用请自行确保业务确认。

### `speed` · 速度档位

```json
{"serial":"32X…","action":"speed","level":3}
→ {"print":{"sequence_id":"18","command":"print_speed","param":"3"}}
```

`level` 为整数 1–4（静音/标准/运动/狂暴）；仅 `RUNNING/PAUSED`。

### `ams_load` / `ams_unload`（别名 `ams` + `load`）· AMS 3H 进料 / 退料

适用 **H3C / P3C 的 AMS 3H（直接连接齿条，unit id 32，9 槽）**。仅当 `capabilities.ams_feed=true` 且 `thermal_unlocked=true`（IDLE / FINISHED / FAILED）；打印、暂停、准备期间一律拒绝。`slot` 为 0–8 的原始槽位号（界面显示为槽 1–9）。

```json
{"serial":"32X…","action":"ams_load","slot":0}
→ {"print":{"command":"ams_change_filament","sequence_id":"19","ams_id":32,"target":32,"slot_id":0,"extruder_id":0,"curr_temp":245,"tar_temp":250}}
```

- 进料：`ams_id=32, target=32, slot_id=k, extruder_id=0`；目标槽必须有料并上报耗材类型，不能是已供料槽。`curr_temp` 取当前热端耗材喷嘴范围 `(min+max)//2`，`tar_temp` 取目标槽范围；未知则 `-1`。打印机会加热喷嘴并可能自动换刀。
- 退料：`{"serial":"32X…","action":"ams_unload","slot":3}` → `target=255, slot_id=255-k, extruder_id=0`。仅可对当前正在供料的 AMS 3H 槽位退料（省略 slot 自动取当前 `ams.active`）；AMS 3H 无回卷机构，结束后可能需要手动抽出余丝。固件进度通过遥测 `ams.tray_now / active` 异步反映，ACK 只代表命令被接受。
- 旧式 `{"action":"ams","load":true,"slot":0}` 也接受，`load` 必须为布尔值；归一化 action 为 `ams_load/ams_unload`。
- 禁止：空槽进料、已供料槽重复进料、其它槽退料、非 AMS 3H 单元/机型、运行中操作。模拟测试覆盖进料两个方向的温区中值与状态回流，真实空闲写回执仍待现场确认。

### `camera_switch`（别名 `switch_camera` / `liveview_camera`）· 实况摄像头切换

仅 H3C / P3C 报告两个可切换实况镜头时可用（`capabilities.liveview_switch=true`，`status.cameras.options` 同时包含 id 4 与 5）。**打印中也可切换**，不影响运动/温度；同一时刻打印机只输出一路实况，切换是全局的，Bambu Studio / Handy / 屏幕也会跟随。

```json
{"serial":"32X…","action":"camera_switch","camera":"birdseye"}
→ {"camera":{"sequence_id":"21","command":"change_liveview_cam_idx","camera_id":5,"peer_name":"studio","version":1}}
```

- `camera`：`"chamber"` = id 4 舱内摄像头，`"birdseye"` = id 5 俯视摄像头（也接受 `"俯视摄像头"` / `"top-down"` 等别名或整数 `camera_id:4|5`）；必须在该机上报的 `status.cameras.options` 中，且不能是当前正在出图的 id。
- `status.cameras`：`{"current":4|5,"current_key":"chamber"|"birdseye","options":[{"id","key","label","active"}],"switchable":true}`。H3C 内部校准传感器 id 1 永不暴露。其它机型/只报告单镜头保持只读。
- 命令走 MQTT QoS1。打印机先在 `camera` 回执返回数值 `result:0`（归一化 `receipts[].state="acked"`），随后 `ipcam.current_liveview` 变为目标 id 才表示画面切换完成。服务端发送后立即丢弃旧相机缓冲，确认后重新建立 RTSP 解码；客户端以“切换中”状态等待并读新画面。
- **2026-12-25 真实 H3C fw 01.01.03.39 双向验证**：正在打印时由 id 4 舱内切到 id 5 俯视，`current_liveview` 4→5，成功切换到俯视镜头并出图；ffmpeg 实测固件在 **3D打印监控模式** 的原始 RTSPS 为 **1632×1224@30fps H.264**，页面当时显示的 1920×1440 是编码器放大输出，并非原生4K。再切回 id 4，`current_liveview` 5→4、回执 `result:0` 归一化 acked，恢复舱内画面（1920×1234，实测 33.6fps）。测试后恢复原舱内设置。验证仅限摄像头选择指令，未向真机发送温控、风速、灯光、任务或 AMS 写入。
- **关于俯视4K**：官方硬件页说明 8MP BirdsEye 在 **2D 俯拍创作模式** 才能输出 **3264×2448@10fps**；3D打印监控模式仅1632×1224@30fps。当前 v3.6 编码上限为1920宽，尚不支持原生3264采集；不要把它显示为4K。尝试官方 `camera.ipcam_resolution_set` 的 `3264x2448` 参数被实机回执 `FAILURE`，未改变固件模式。


### 被禁止的 action

`home / jog / move / extrude / gcode / gcode_line / print_file / delete_file` 等一律 `400`，错误会提示已停用。原 `action:"ams"` 不再是禁止动作，必须带 `load` 或使用 `ams_load / ams_unload`。未知动作 `400 未知控制动作`。HTTP API 与 MCP/Agent 请只调用安全白名单动作。

## 3. 相机接口

### 原始 H.264 直通（v3.7 默认，客户端解码）

`GET /api/camera/original?serial=<序列号>`：实时 `video/mp4`（fragmented MP4，`ftyp/moov` 初始化段 + `moof/mdat` 分片），响应头 `X-Bambu-Video-Mode: original-h264-copy`。FFmpeg 从 RTSPS 读流后仅用 `-c:v copy` 重新封装，**不服务端解码、不缩放、不生成 JPEG/MJPEG、不经过 libx264**。浏览器通过 MSE `SourceBuffer` 或原生播放器解码；GPU 可用时由客户端硬解。真实3D监控模式实测：舱内1680×1080@30fps、俯视1632×1224@30fps，H.264 High（如 `avc1.641029`）；原始码率约1Mbps。

- 仅真实 H3C/P3C RTSPS 相机可用；离线演示、相机功能关闭、正在 HLS 输出或已有原始流 viewer 返回 `409`。同一打印机只允许一个原始流查看页；与 MJPEG 共享“同时只占一路 RTSP”，原始直通开始时释放MJPEG worker。
- 浏览器关闭该连接/离开总览后后端FFmpeg终止，不常驻；切换摄像头时旧流断开，固件确认后客户端重新请求。无第三方 JS/CDN；不支持 MSE/H.264 的浏览器自动回退 MJPEG。
- **v3.8 页面播放策略**：前端首页不再自动请求 /api/camera/original 或 /api/camera/stream。用户点击相机中央播放键后才开始拉流；暂停会断开流并保留客户端最后一帧封面。播放时进度、喷嘴/热床温度由 /api/state 数据作 DOM 叠加显示，不修改视频像素或原始码流；/api/camera/original HTTP 接口本身仍是点击后按需拉取的实时流，直接调用该接口不属于页面自动播放。

### 兼容 MJPEG（NAS 解码缩放，可按需选择）

`GET /api/camera/stream?serial=<序列号>`：`multipart/x-mixed-replace; boundary=frame` MJPEG，每帧完整 JPEG。首次连接触发按需拉流，多个 HTTP viewer 共享同一个解码器/帧缓冲。断开后无 viewer 约 6 秒停止。相机功能关闭返回 `409`。兼容模式由NAS硬解后按 `BAMBU_CAMERA_WIDTH`（默认1920，最大1920）缩放并用 `BAMBU_CAMERA_QUALITY`（默认2）重编码，属于转码回退而非原始画质。

`GET /api/camera/frame?serial=<序列号>`：当前最新 JPEG；无帧 `404`；响应头 `X-Frame-Seq`。

`POST /api/camera/stop` `{"serial":"…"}`：停止该机直播输出与相机。`/api/camera/stream` 不适用于需要容器封装或 H.264 的直播软件，请用 HLS。

## 4. 直播输出接口

### HLS 拉流

- `POST /api/live/start` `{"serial":"…"}` → `{"ok":true,"live":{…}}`；状态 `starting → live`，或 `error`（返回 `ok:false` 与原因）。
- `GET /api/live/hls/<serial>/index.m3u8`：标准 HLS；首次 GET 若未开启则自动启动。编码器启动前几秒可能 `503`。类型 `application/vnd.apple.mpegurl`。
- `GET /api/live/hls/<serial>/seg_00000.ts`：MPEG-TS 分片，`video/mp2t`；仅字母数字序列号、五位数字分片名，路径穿越拒绝。类型 `video/mp2t`。
- `POST /api/live/stop` `{"serial":"…"}` → `{"ok":true,"live":{"state":"idle",…}}`。清空队列并释放编码器；不影响打印机任务。
- `GET /api/state` 的 `live`：`state/frames/playlist_ready/fps/bitrate_kbps/last_frame_age`。环境变量 `BAMBU_LIVE_FPS`、`BAMBU_LIVE_BITRATE_KBPS`。

HLS 使用本地临时目录 `BAMBU_LIVE_DIR` 或系统临时目录；无需公网或第三方服务；`/api/live/hls/…` 响应带 `Access-Control-Allow-Origin: *` 便于导播网页拉流。写/启停 POST 仍需同源或非浏览器脚本。

### RTMP / RTMPS / SRT 直接转发

`POST /api/live/push`（别名 `/api/live/push/start`）：

```json
{"serial":"32X…","url":"rtmp://live.example.com/live/stream-key"}
```

`200 {"ok":true,"push":{"state":"starting","target":"rtmp://live.example.com/live/••••••","frames":0,…}}`。只接受 `rtmp:// / rtmps:// / srt://`；其他 `400`。目标只在内存；状态/日志脱敏。状态 `starting→live`，进程异常退出 `error` 并带脱敏 stderr。`POST /api/live/push/stop` `{"serial":"…"}` 停止；同序列号另一目标再调用会先停旧再开新。观察/转发依赖相机已启用；关闭相机功能会同时停止直播与推流。

## 5. 功能、设备与配置

- `POST /api/features` `{"camera":false,"control":true}` 或单字段；返回生效 `features` 并持久化。`control:false` 后全部 `/api/control` 返回 403；`camera:false` 后相机/HLS/推流启动返回 409 或界面禁用，并停止已有输出。离线演示不写磁盘。
- `POST /api/printers` `{"name":"可选","ip":"192.168.31.170","serial":"32X…","access_code":"…","model":"可选"}` → `201 {"printer":{snapshot}}`；同序列号更新（访问码留空可保留旧值，但界面不提供回显）。校验 IPv4、序列号 8–32 位字母数字、访问码 4–64 位且无空白。启动局域网 MQTT，不验证云。错误 `400`。
- `DELETE /api/printers?serial=<序列号>` → `{"ok":true}`，停止该设备、移除私有配置；演示模式拒绝。
- `POST /api/refresh` `{"serial":"…"}`：请求 `pushall` 全量快照。
- `POST /api/client-error`：前端异常上报写日志（非调试可不用）。
- `GET /tutorial`、`GET /api/docs`：静态教程/本文档可视化版；`GET /web screenshots…` 静态。

## 6. Python / curl 示例

```bash
BASE=http://192.168.31.100:8770
SERIAL=32XC9B06B6B0700699

# 自定义大屏：轮询状态
curl -s "$BASE/api/state" | jq '.printers[0] | {name:.name,state:.status.state,progress:.status.progress,nozzle:.status.nozzle,bed:.status.bed,chamber:.status.chamber}'

# 空闲时调温（示例值，请确认机型/材料/安全）
curl -s -X POST "$BASE/api/control" -H 'Content-Type: application/json' \
  -d '{"serial":"'$SERIAL'","action":"set_temp","channel":"bed","value":60}'

# 开舱灯 / 关舱灯（打印中也可用）
curl -s -X POST "$BASE/api/control" -H 'Content-Type: application/json' \
  -d '{"serial":"'$SERIAL'","action":"light","on":true}'

# 开启直播并取 HLS（主机对 OBS 可达）
curl -s -X POST "$BASE/api/live/start" -H 'Content-Type: application/json' -d '{"serial":"'$SERIAL'"}'
ffprobe -hide_banner "$BASE/api/live/hls/$SERIAL/index.m3u8"
```

```python
import json, time, urllib.request
BASE = "http://192.168.31.100:8770"
SERIAL = "32XC9B06B6B0700699"

def get(path):
    return json.load(urllib.request.urlopen(BASE + path, timeout=8))

def action(payload):
    req = urllib.request.Request(BASE + "/api/control", data=json.dumps({"serial": SERIAL, **payload}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    return json.load(urllib.request.urlopen(req, timeout=8))

# 只读监控循环：所有上报字段都在 raw；需要友好值时取 status
while True:
    state = get("/api/state")["printers"][0]
    s = state["status"]
    print(s["state"], s["progress"], s["nozzle"], [t.get("message") for t in state["receipts"][-1:]])
    # 仅空闲时示范写入；请按自身需求删改
    # if s["state"] == "IDLE" and s["capabilities"]["temperature"]:
    #     print(action({"action": "set_temp", "channel": "nozzle", "value": 200}))
    time.sleep(1)
```

## 7. 错误码与版本

- `200` 成功；`201` 新建设备；`400` 参数/白名单/联锁拒绝；`403` 功能停用或跨站；`404` 路径/设备不存在；`409` 相机/直播功能停用或资源未启用；`503` HLS 尚未生成（重试）；`500` 服务内部错误（写日志，不返回凭据）。
- 版本 `3.18.0` 无云登录/云验证/文件/运动端点，调用它们得 `404`/`400`。API 变更将随 README/版本号注明；本项目非官方 Bambu Lab 产品。