use base64::Engine;
use md5::compute;
use native_tls::TlsConnector;
use std::collections::HashMap;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpStream;
use tokio::time::{timeout, Duration, Instant};
use tokio_native_tls::TlsStream;

const START: &[u8] = &[0, 0, 0, 1];

#[derive(Clone, Debug)]
pub struct RtspFrame {
    pub data: Vec<u8>,
    pub keyframe: bool,
    pub timestamp_us: u64,
}

pub fn encode_frame(frame: &RtspFrame) -> Vec<u8> {
    let mut out = Vec::with_capacity(13 + frame.data.len());
    out.extend_from_slice(&(frame.data.len() as u32).to_be_bytes());
    out.push(if frame.keyframe { 1 } else { 0 });
    out.extend_from_slice(&frame.timestamp_us.to_be_bytes());
    out.extend_from_slice(&frame.data);
    out
}

pub fn frame_bytes(frame: &RtspFrame) -> Vec<u8> {
    encode_frame(frame)
}

fn md5_hex(s: &str) -> String {
    format!("{:x}", compute(s.as_bytes()))
}

fn quoted_field(header: &str, key: &str) -> Option<String> {
    let needle = format!("{}=", key);
    let start = header.find(&needle)? + needle.len();
    let rest = &header[start..];
    let q1 = rest.find('"')?;
    let after = &rest[q1 + 1..];
    let q2 = after.find('"')?;
    Some(after[..q2].to_string())
}

fn line_value<'a>(sdp: &'a str, prefix: &str) -> Option<&'a str> {
    for line in sdp.lines() {
        let t = line.trim();
        if t.len() >= prefix.len() && t[..prefix.len()].eq_ignore_ascii_case(prefix) {
            return Some(t[prefix.len()..].trim());
        }
    }
    None
}

fn hex_nibble(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

fn parse_hex6(s: &str) -> Option<String> {
    let bytes = s.as_bytes();
    if bytes.len() < 6 {
        return None;
    }
    let mut out = String::with_capacity(6);
    for b in &bytes[..6] {
        let n = hex_nibble(*b)?;
        out.push(if n < 10 {
            (b'0' + n) as char
        } else {
            (b'a' + n - 10) as char
        });
    }
    Some(out)
}

pub struct RtspSession {
    stream: Option<TlsStream<TcpStream>>,
    buf: Vec<u8>,
    pending: Vec<Vec<u8>>,
    cseq: u32,
    realm: String,
    nonce: String,
    session_id: String,
    sps: Vec<u8>,
    pps: Vec<u8>,
    pub codec: String,
    base: String,
    host: String,
    path: String,
    password: String,
    closed: bool,
    seen_key: bool,
    cur_ts: Option<u32>,
    base_ts: u32,
    last_ts: u32,
    ext_ts: i64,
    ts_us: u64,
    nals: Vec<Vec<u8>>,
    fu: Option<Vec<u8>>,
}

impl RtspSession {
    fn authorization(&self, method: &str, uri: &str) -> String {
        let ha1 = md5_hex(&format!("bblp:{}:{}", self.realm, self.password));
        let ha2 = md5_hex(&format!("{}:{}", method, uri));
        let response = md5_hex(&format!("{}:{}:{}", ha1, self.nonce, ha2));
        format!(
            "Digest username=\"bblp\", realm=\"{}\", nonce=\"{}\", uri=\"{}\", response=\"{}\"",
            self.realm, self.nonce, uri, response
        )
    }

    async fn fill(&mut self, need: usize, timeout_ms: u64) -> Result<bool, String> {
        if self.buf.len() >= need {
            return Ok(true);
        }
        let deadline = Instant::now() + Duration::from_millis(timeout_ms);
        loop {
            let remain = deadline.saturating_duration_since(Instant::now());
            if remain.is_zero() {
                return Ok(self.buf.len() >= need);
            }
            let mut tmp = vec![0u8; 65536.max(need - self.buf.len()).min(262144)];
            let read = {
                let stream = self.stream.as_mut().ok_or_else(|| "RTSPS 连接已关闭".to_string())?;
                timeout(remain, stream.read(&mut tmp)).await
            };
            match read {
                Ok(Ok(0)) => return Err("打印机关闭了 RTSPS 连接".to_string()),
                Ok(Ok(n)) => self.buf.extend_from_slice(&tmp[..n]),
                Ok(Err(e)) => return Err(format!("RTSPS 读取失败：{}", e)),
                Err(_) => return Ok(self.buf.len() >= need),
            }
            if self.buf.len() >= need {
                return Ok(true);
            }
        }
    }

    async fn read_rtsp(
        &mut self,
        timeout_ms: u64,
    ) -> Result<(String, HashMap<String, String>, Vec<u8>), String> {
        let deadline = Instant::now() + Duration::from_millis(timeout_ms);
        loop {
            let remain = deadline.saturating_duration_since(Instant::now());
            if remain.is_zero() {
                return Err("RTSP 协商超时".to_string());
            }
            let step = remain.as_millis().min(500) as u64;
            if self.buf.starts_with(b"$") {
                if self.buf.len() < 4 && !self.fill(4, step).await? {
                    continue;
                }
                if self.buf.len() < 4 {
                    continue;
                }
                let ln = u16::from_be_bytes([self.buf[2], self.buf[3]]) as usize;
                if self.buf.len() < 4 + ln && !self.fill(4 + ln, step).await? {
                    continue;
                }
                if self.buf.len() < 4 + ln {
                    continue;
                }
                let ch = self.buf[1];
                let payload = self.buf[4..4 + ln].to_vec();
                self.buf.drain(..4 + ln);
                if ch == 0 {
                    self.pending.push(payload);
                }
                continue;
            }
            if self.buf.is_empty() && !self.fill(1, step).await? {
                continue;
            }
            if !self.buf.starts_with(b"RTSP/") {
                if let Some(idx) = self.buf.windows(5).position(|w| w == b"RTSP/") {
                    self.buf.drain(..idx);
                } else {
                    if self.buf.len() > 4 {
                        self.buf.drain(..self.buf.len() - 4);
                    }
                    let need = self.buf.len() + 1;
                    if !self.fill(need, step).await? {
                        continue;
                    }
                }
                continue;
            }
            let term = match self.buf.windows(4).position(|w| w == b"\r\n\r\n") {
                Some(i) => i,
                None => {
                    let need = self.buf.len() + 1;
                    if !self.fill(need, step).await? {
                        continue;
                    }
                    continue;
                }
            };
            let head = match std::str::from_utf8(&self.buf[..term]) {
                Ok(s) => s.to_string(),
                Err(_) => String::from_utf8_lossy(&self.buf[..term]).to_string(),
            };
            let mut lines = head.split("\r\n");
            let status = lines.next().unwrap_or("").to_string();
            let mut headers = HashMap::new();
            for line in lines {
                if let Some((k, v)) = line.split_once(':') {
                    headers.insert(k.trim().to_ascii_lowercase(), v.trim().to_string());
                }
            }
            let clen = headers
                .get("content-length")
                .and_then(|s| s.trim().parse::<usize>().ok())
                .unwrap_or(0);
            let total = term + 4 + clen;
            if self.buf.len() < total && !self.fill(total, step).await? {
                continue;
            }
            if self.buf.len() < total {
                continue;
            }
            let body = self.buf[term + 4..total].to_vec();
            self.buf.drain(..total);
            return Ok((status, headers, body));
        }
    }

    async fn request(
        &mut self,
        method: &str,
        uri: &str,
        extra: &[(&str, &str)],
        authorize: bool,
    ) -> Result<(String, HashMap<String, String>, Vec<u8>), String> {
        self.cseq = self.cseq.saturating_add(1);
        let mut lines = vec![
            format!("{} {} RTSP/1.0", method, uri),
            format!("CSeq: {}", self.cseq),
            "User-Agent: BambuDeck-Lean/1.0".to_string(),
        ];
        if authorize {
            lines.push(format!("Authorization: {}", self.authorization(method, uri)));
        }
        for (k, v) in extra {
            lines.push(format!("{}: {}", k, v));
        }
        let req = format!("{}\r\n\r\n", lines.join("\r\n"));
        {
            let stream = self.stream.as_mut().ok_or_else(|| "RTSPS 连接已关闭".to_string())?;
            timeout(Duration::from_secs(8), stream.write_all(req.as_bytes()))
                .await
                .map_err(|_| "RTSPS 发送超时".to_string())?
                .map_err(|e| format!("RTSPS 发送失败：{}", e))?;
        }
        let (status, headers, body) = self.read_rtsp(8000).await?;
        if status.contains(" 401") {
            if let Some(challenge) = headers.get("www-authenticate") {
                if let Some(realm) = quoted_field(challenge, "realm") {
                    self.realm = realm;
                }
                if let Some(nonce) = quoted_field(challenge, "nonce") {
                    self.nonce = nonce;
                }
            }
        }
        Ok((status, headers, body))
    }

    pub async fn connect(host: &str, port: u16, path: &str, password: &str) -> Result<Self, String> {
        let addr = format!("{}:{}", host, port);
        let tcp = timeout(Duration::from_secs(5), TcpStream::connect(&addr))
            .await
            .map_err(|_| "无法连接打印机 RTSPS：连接超时".to_string())?
            .map_err(|e| format!("无法连接打印机 RTSPS：{}", e))?;
        let _ = tcp.set_nodelay(true);
        let connector = TlsConnector::builder()
            .danger_accept_invalid_certs(true)
            .danger_accept_invalid_hostnames(true)
            .build()
            .map_err(|e| format!("TLS 初始化失败：{}", e))?;
        let tls = tokio_native_tls::TlsConnector::from(connector);
        let stream = timeout(Duration::from_secs(5), tls.connect(host, tcp))
            .await
            .map_err(|_| "RTSPS TLS 握手超时".to_string())?
            .map_err(|e| format!("RTSPS TLS 握手失败：{}", e))?;

        let path = if path.starts_with('/') {
            path.to_string()
        } else {
            format!("/{}", path)
        };
        let base = format!("rtsps://{}:{}{}", host, port, path);
        let mut s = Self {
            stream: Some(stream),
            buf: Vec::new(),
            pending: Vec::new(),
            cseq: 0,
            realm: String::new(),
            nonce: String::new(),
            session_id: String::new(),
            sps: Vec::new(),
            pps: Vec::new(),
            codec: "avc1.641029".to_string(),
            base: base.clone(),
            host: host.to_string(),
            path: path.clone(),
            password: password.to_string(),
            closed: false,
            seen_key: false,
            cur_ts: None,
            base_ts: 0,
            last_ts: 0,
            ext_ts: 0,
            ts_us: 0,
            nals: Vec::new(),
            fu: None,
        };
        s.request("OPTIONS", &base, &[], false).await?;
        let (status, _, body) = s
            .request("DESCRIBE", &base, &[("Accept", "application/sdp")], false)
            .await?;
        let (status, _, body) = if status.contains(" 401") {
            s.request("DESCRIBE", &base, &[("Accept", "application/sdp")], true)
                .await?
        } else {
            (status, HashMap::new(), body)
        };
        if !status.contains(" 200") {
            return Err(format!("RTSPS 认证失败（状态：{}）；请检查访问码", status));
        }
        let sdp = String::from_utf8_lossy(&body).to_string();
        let rtpmap = line_value(&sdp, "a=rtpmap:");
        let has_h264 = rtpmap
            .map(|v| v.to_ascii_uppercase().contains("H264/90000"))
            .unwrap_or(false);
        if !has_h264 {
            return Err("打印机视频不是 H.264，精简版不支持此相机格式".to_string());
        }
        if let Some(fmtp_line) = line_value(&sdp, "a=fmtp:") {
            if let Some(idx) = fmtp_line.to_ascii_lowercase().find("profile-level-id=") {
                let tail = &fmtp_line[idx + "profile-level-id=".len()..];
                let end = tail.find(';').unwrap_or(tail.len());
                if let Some(pl) = parse_hex6(tail[..end].trim()) {
                    s.codec = format!("avc1.{}", pl);
                }
            }
            let sprop = fmtp_line
                .split(';')
                .find_map(|part| {
                    let t = part.trim();
                    if t.to_ascii_lowercase().starts_with("sprop-parameter-sets=") {
                        Some(t["sprop-parameter-sets=".len()..].trim())
                    } else {
                        None
                    }
                })
                .ok_or_else(|| "打印机的 H.264 流缺少 SPS/PPS 参数".to_string())?;
            let mut parts = sprop.split(',');
            let sps_b64 = parts.next().unwrap_or("").trim();
            let pps_b64 = parts.next().unwrap_or("").trim();
            s.sps = base64::engine::general_purpose::STANDARD
                .decode(sps_b64)
                .map_err(|e| format!("无法解析 H.264 SPS：{}", e))?;
            s.pps = base64::engine::general_purpose::STANDARD
                .decode(pps_b64)
                .map_err(|e| format!("无法解析 H.264 PPS：{}", e))?;
        } else {
            return Err("打印机的 H.264 流缺少 SPS/PPS 参数".to_string());
        }
        let mut control = "track1".to_string();
        for line in sdp.lines() {
            let t = line.trim();
            if t.len() >= 10 && t[..10].eq_ignore_ascii_case("a=control:") {
                let v = t[10..].trim();
                if !v.is_empty() && v != "*" {
                    control = v.to_string();
                }
            }
        }
        let setup_uri = if control.starts_with("rtsp://") || control.starts_with("rtsps://") {
            control.clone()
        } else {
            format!(
                "rtsps://{}{}/{}",
                s.host,
                s.path.trim_end_matches('/'),
                control.trim_start_matches('/')
            )
        };
        let (status, headers, _) = s
            .request(
                "SETUP",
                &setup_uri,
                &[("Transport", "RTP/AVP/TCP;unicast;interleaved=0-1")],
                true,
            )
            .await?;
        if !status.contains(" 200") {
            return Err(format!("RTSPS SETUP 失败：{}", status));
        }
        s.session_id = headers
            .get("session")
            .map(|v| v.split(';').next().unwrap_or("").trim().to_string())
            .unwrap_or_default();
        let play_uri = format!("rtsps://{}{}/", s.host, s.path.trim_end_matches('/'));
        let session_id = s.session_id.clone();
        let (status, _, _) = s
            .request(
                "PLAY",
                &play_uri,
                &[
                    ("Range", "npt=0.000-"),
                    ("Session", session_id.as_str()),
                ],
                true,
            )
            .await?;
        if !status.contains(" 200") {
            return Err(format!("RTSPS PLAY 失败：{}", status));
        }
        Ok(s)
    }

    async fn next_rtp(&mut self) -> Result<Option<Vec<u8>>, String> {
        if let Some(pkt) = self.pending.pop() {
            return Ok(Some(pkt));
        }
        let deadline = Instant::now() + Duration::from_secs(4);
        loop {
            if self.closed {
                return Ok(None);
            }
            let remain = deadline.saturating_duration_since(Instant::now());
            if remain.is_zero() {
                return Err("等待相机画面超时".to_string());
            }
            let step = remain.as_millis().min(250) as u64;
            if self.buf.starts_with(b"$") {
                if self.buf.len() < 4 && !self.fill(4, step).await? {
                    continue;
                }
                if self.buf.len() < 4 {
                    continue;
                }
                let ln = u16::from_be_bytes([self.buf[2], self.buf[3]]) as usize;
                if self.buf.len() < 4 + ln && !self.fill(4 + ln, step).await? {
                    continue;
                }
                if self.buf.len() < 4 + ln {
                    continue;
                }
                let ch = self.buf[1];
                let payload = self.buf[4..4 + ln].to_vec();
                self.buf.drain(..4 + ln);
                if ch == 0 {
                    return Ok(Some(payload));
                }
                continue;
            }
            if !self.buf.is_empty() {
                let _ = self.read_rtsp(500).await;
                continue;
            }
            if !self.fill(1, step).await? {
                continue;
            }
        }
    }

    fn flush(&mut self) -> Option<RtspFrame> {
        let nals = std::mem::take(&mut self.nals);
        if nals.is_empty() {
            return None;
        }
        let mut has_idr = false;
        let mut has_vcl = false;
        let mut has_sps = false;
        let mut has_pps = false;
        for n in &nals {
            if let Some(&t) = n.first() {
                let ty = t & 0x1f;
                if ty == 5 {
                    has_idr = true;
                }
                if (1..=5).contains(&ty) {
                    has_vcl = true;
                }
                if ty == 7 {
                    has_sps = true;
                }
                if ty == 8 {
                    has_pps = true;
                }
            }
        }
        if !has_vcl {
            return None;
        }
        if !self.seen_key {
            if !has_idr {
                return None;
            }
            self.seen_key = true;
        }
        let mut out_nals = nals;
        if has_idr && !(has_sps && has_pps) {
            let mut prefix = Vec::with_capacity(2);
            if !self.sps.is_empty() {
                prefix.push(self.sps.clone());
            }
            if !self.pps.is_empty() {
                prefix.push(self.pps.clone());
            }
            prefix.extend(out_nals);
            out_nals = prefix;
        }
        let mut data = Vec::new();
        for n in out_nals {
            if n.is_empty() {
                continue;
            }
            data.extend_from_slice(START);
            data.extend_from_slice(&n);
        }
        if data.is_empty() {
            return None;
        }
        Some(RtspFrame {
            data,
            keyframe: has_idr,
            timestamp_us: self.ts_us,
        })
    }

    pub async fn next_frame(&mut self) -> Result<Option<RtspFrame>, String> {
        while !self.closed {
            let rtp = match self.next_rtp().await {
                Ok(Some(p)) => p,
                Ok(None) => return Ok(None),
                Err(e) => {
                    if self.closed {
                        return Ok(None);
                    }
                    return Err(e);
                }
            };
            if rtp.len() < 12 || (rtp[0] >> 6) != 2 {
                continue;
            }
            let marker = (rtp[1] & 0x80) != 0;
            let ts = u32::from_be_bytes([rtp[4], rtp[5], rtp[6], rtp[7]]);
            let mut off = 12usize + 4 * (rtp[0] & 0x0f) as usize;
            if (rtp[0] & 0x10) != 0 {
                if rtp.len() < off + 4 {
                    continue;
                }
                let ext_len = u16::from_be_bytes([rtp[off + 2], rtp[off + 3]]) as usize;
                off += 4 + 4 * ext_len;
            }
            if rtp.len() <= off {
                continue;
            }
            let payload = &rtp[off..];
            match self.cur_ts {
                None => {
                    self.cur_ts = Some(ts);
                    self.base_ts = ts;
                    self.last_ts = ts;
                    self.ext_ts = 0;
                }
                Some(cur) if ts != cur => {
                    if let Some(frame) = self.flush() {
                        return Ok(Some(frame));
                    }
                    let delta = ts.wrapping_sub(self.last_ts) as i32;
                    self.ext_ts = self.ext_ts.saturating_add(delta as i64);
                    self.last_ts = ts;
                    self.cur_ts = Some(ts);
                }
                _ => {}
            }
            self.ts_us = ((self.ext_ts.saturating_mul(1_000_000)) / 90_000).max(0) as u64;
            let ty = payload[0] & 0x1f;
            if (1..=23).contains(&ty) {
                self.nals.push(payload.to_vec());
            } else if ty == 24 {
                let mut pos = 1usize;
                while pos + 2 <= payload.len() {
                    let ln = u16::from_be_bytes([payload[pos], payload[pos + 1]]) as usize;
                    pos += 2;
                    if ln == 0 || pos + ln > payload.len() {
                        break;
                    }
                    self.nals.push(payload[pos..pos + ln].to_vec());
                    pos += ln;
                }
            } else if ty == 28 {
                if payload.len() < 2 {
                    continue;
                }
                let fu = payload[1];
                let start = (fu & 0x80) != 0;
                let end = (fu & 0x40) != 0;
                let nt = fu & 0x1f;
                if start {
                    let mut n = Vec::with_capacity(payload.len());
                    n.push((payload[0] & 0xe0) | nt);
                    n.extend_from_slice(&payload[2..]);
                    self.fu = Some(n);
                } else if let Some(ref mut cur) = self.fu {
                    cur.extend_from_slice(&payload[2..]);
                    if end {
                        if let Some(done) = self.fu.take() {
                            self.nals.push(done);
                        }
                    }
                }
            }
            if marker {
                if let Some(frame) = self.flush() {
                    return Ok(Some(frame));
                }
            }
        }
        Ok(None)
    }

    pub fn close(&mut self) {
        self.closed = true;
        self.stream = None;
        self.buf.clear();
        self.pending.clear();
        self.nals.clear();
        self.fu = None;
    }
}
