//! Minimal MQTT 3.1.1 client for Bambu Lab LAN TLS brokers (port 8883).
//!
//! Only the operations needed by Bambu Deck are implemented: CONNECT with username/password,
//! SUBSCRIBE to device/{serial}/report, PUBLISH QoS0/QoS1 to device/{serial}/request,
//! PINGREQ and DISCONNECT. The printer uses an ephemeral self-signed TLS certificate, so
//! certificate and hostname verification are explicitly disabled (native-tls danger flags).

use std::time::Duration;

use rand::Rng;
use serde_json::Value;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpStream;
use tokio::time::Instant;
use tokio_native_tls::{TlsConnector, TlsStream};

pub const PUSHALL_PAYLOAD: &str =
    r#"{"pushing":{"sequence_id":"0","command":"pushall","version":1,"push_target":1}}"#;
pub const GET_VERSION_PAYLOAD: &str = r#"{"info":{"sequence_id":"0","command":"get_version"}}"#;

pub struct MqttClient {
    stream: TlsStream<TcpStream>,
    packet_id: u16,
    serial: String,
}

impl MqttClient {
    pub async fn connect(ip: &str, serial: &str, access_code: &str) -> Result<Self, String> {
        let tcp = tokio::time::timeout(Duration::from_secs(6), TcpStream::connect((ip, 8883)))
            .await
            .map_err(|_| format!("MQTT 连接 {}:8883 超时", ip))?
            .map_err(|e| format!("MQTT 连接失败：{}", e))?;
        tcp.set_nodelay(true)
            .map_err(|e| format!("设置 TCP_NODELAY 失败：{}", e))?;

        let connector = native_tls::TlsConnector::builder()
            .danger_accept_invalid_certs(true)
            .danger_accept_invalid_hostnames(true)
            .build()
            .map_err(|e| format!("创建 TLS 上下文失败：{}", e))?;
        let connector = TlsConnector::from(connector);
        let stream = tokio::time::timeout(Duration::from_secs(6), connector.connect(ip, tcp))
            .await
            .map_err(|_| format!("MQTT TLS 握手超时：{}:8883", ip))?
            .map_err(|e| format!("MQTT TLS 握手失败：{}", e))?;

        let client_id = {
            let mut rng = rand::thread_rng();
            let mut suffix = String::with_capacity(16);
            for _ in 0..4 { suffix.push_str(&format!("{:02x}", rng.gen::<u8>())); }
            format!("bambu-deck-{}", suffix)
        };
        let mut client = Self {
            stream,
            packet_id: 0,
            serial: serial.to_string(),
        };
        client.send_connect(&client_id, "bblp", access_code).await?;
        client.read_connack().await?;
        Ok(client)
    }

    pub async fn subscribe_report(&mut self, serial: &str) -> Result<(), String> {
        let topic = format!("device/{}/report", serial);
        let mut body = Vec::new();
        body.extend_from_slice(&self.next_packet_id().to_be_bytes());
        append_string(&mut body, &topic);
        body.push(0x00); // QoS 0
        self.send_packet(0x82, &body).await
    }

    pub async fn publish(&mut self, topic: &str, payload: &str, qos: u8) -> Result<(), String> {
        if qos > 1 {
            return Err("MQTT 精简客户端仅支持 QoS 0/1".to_string());
        }
        let mut body = Vec::new();
        append_string(&mut body, topic);
        if qos == 1 {
            body.extend_from_slice(&self.next_packet_id().to_be_bytes());
        }
        body.extend_from_slice(payload.as_bytes());
        let first = if qos == 1 { 0x32 } else { 0x30 };
        self.send_packet(first, &body).await
    }

    pub async fn ping(&mut self) -> Result<(), String> {
        self.send_packet(0xC0, &[]).await
    }

    /// Wait only for the first header byte; once a packet starts, read it completely without cancellation.
    async fn read_packet_first_timeout(&mut self, wait: Duration) -> Result<Option<(u8, u8, Vec<u8>)>, String> {
        let mut first = [0u8; 1];
        match tokio::time::timeout(wait, self.stream.read_exact(&mut first)).await {
            Err(_) => return Ok(None),
            Ok(Err(e)) if e.kind() == std::io::ErrorKind::UnexpectedEof => return Ok(None),
            Ok(Err(e)) => return Err(format!("读取 MQTT 报文头失败：{}", e)),
            Ok(Ok(_)) => {}
        }
        let ptype = first[0] >> 4;
        let flags = first[0] & 0x0F;
        let remaining = self.read_remaining_length().await?;
        let mut body = vec![0u8; remaining];
        if remaining > 0 {
            self.stream.read_exact(&mut body).await
                .map_err(|e| format!("读取 MQTT 报文体失败：{}", e))?;
        }
        Ok(Some((ptype, flags, body)))
    }

    /// Returns (packet_type, body). For PUBLISH flags use read_packet_with_flags.
    pub async fn read_packet(&mut self) -> Result<Option<(u8, Vec<u8>)>, String> {
        Ok(self
            .read_packet_with_flags()
            .await?
            .map(|(ptype, _flags, body)| (ptype, body)))
    }

    /// Returns (packet_type, flags, body).
    pub async fn read_packet_with_flags(&mut self) -> Result<Option<(u8, u8, Vec<u8>)>, String> {
        let mut first = [0u8; 1];
        match self.stream.read_exact(&mut first).await {
            Ok(_) => {}
            Err(e) if e.kind() == std::io::ErrorKind::UnexpectedEof => return Ok(None),
            Err(e) => return Err(format!("读取 MQTT 报文头失败：{}", e)),
        }
        let ptype = first[0] >> 4;
        let flags = first[0] & 0x0F;
        let remaining = self.read_remaining_length().await?;
        let mut body = vec![0u8; remaining];
        if remaining > 0 {
            self.stream
                .read_exact(&mut body)
                .await
                .map_err(|e| format!("读取 MQTT 报文体失败：{}", e))?;
        }
        Ok(Some((ptype, flags, body)))
    }

    /// Read until a JSON report packet arrives or timeout elapses.
    pub async fn recv_report(&mut self, timeout: Duration) -> Result<Option<Value>, String> {
        let deadline = Instant::now() + timeout;
        let expected = format!("device/{}/report", self.serial);
        loop {
            let now = Instant::now();
            if now >= deadline {
                return Ok(None);
            }
            let (ptype, flags, body) = match self.read_packet_first_timeout(deadline - now).await {
                Ok(Some(x)) => x,
                Ok(None) => return Ok(None),
                Err(e) => return Err(e),
            };
            if ptype != 3 {
                // PINGRESP (13), CONNACK (2), PUBACK (4), etc. are ignored.
                continue;
            }
            let qos = (flags >> 1) & 0x03;
            if qos > 1 {
                continue;
            }
            if let Some((topic, payload)) = parse_publish(flags, &body) {
                if topic == expected {
                    if let Ok(value) = serde_json::from_slice::<Value>(payload) {
                        return Ok(Some(value));
                    }
                }
            }
        }
    }

    pub async fn disconnect(&mut self) -> Result<(), String> {
        let _ = self.send_packet(0xE0, &[]).await;
        self.stream
            .shutdown()
            .await
            .map_err(|e| format!("关闭 MQTT 连接失败：{}", e))
    }

    // -- internals ------------------------------------------------------------

    fn next_packet_id(&mut self) -> u16 {
        self.packet_id = (self.packet_id % 65535) + 1;
        self.packet_id
    }

    async fn send_connect(&mut self, client_id: &str, username: &str, password: &str) -> Result<(), String> {
        let flags = 0x02 | 0x80 | 0x40; // clean session + username + password
        let mut body = Vec::new();
        append_string(&mut body, "MQTT");
        body.push(0x04); // MQTT 3.1.1
        body.push(flags);
        body.extend_from_slice(&60u16.to_be_bytes()); // keepalive 60s
        append_string(&mut body, client_id);
        append_string(&mut body, username);
        append_string(&mut body, password);
        self.send_packet(0x10, &body).await
    }

    async fn read_connack(&mut self) -> Result<(), String> {
        for _ in 0..6 {
            let packet = match tokio::time::timeout(Duration::from_secs(6), self.read_packet()).await {
                Ok(res) => res?,
                Err(_) => return Err("等待 CONNACK 超时".to_string()),
            };
            let (ptype, body) = match packet {
                Some(x) => x,
                None => return Err("等待 CONNACK 时连接关闭".to_string()),
            };
            if ptype != 2 {
                continue;
            }
            if body.len() < 2 {
                return Err("CONNACK 报文异常".to_string());
            }
            return match body[1] {
                0 => Ok(()),
                4 | 5 => Err("访问码错误（MQTT 认证失败）".to_string()),
                1 => Err("MQTT 协议版本不被支持".to_string()),
                2 => Err("MQTT 客户端标识被拒绝".to_string()),
                3 => Err("MQTT 服务不可用".to_string()),
                code => Err(format!("MQTT 连接被拒绝（返回码 {}）", code)),
            };
        }
        Err("未收到 CONNACK".to_string())
    }

    async fn send_packet(&mut self, first: u8, body: &[u8]) -> Result<(), String> {
        let mut out = Vec::with_capacity(body.len() + 8);
        out.push(first);
        encode_remaining_length(body.len(), &mut out);
        out.extend_from_slice(body);
        self.stream
            .write_all(&out)
            .await
            .map_err(|e| format!("发送 MQTT 报文失败：{}", e))?;
        self.stream
            .flush()
            .await
            .map_err(|e| format!("刷新 MQTT 连接失败：{}", e))
    }

    async fn read_remaining_length(&mut self) -> Result<usize, String> {
        let mut value = 0usize;
        let mut multiplier = 1usize;
        for _ in 0..4 {
            let mut b = [0u8; 1];
            self.stream
                .read_exact(&mut b)
                .await
                .map_err(|e| format!("读取 MQTT 长度失败：{}", e))?;
            value += ((b[0] & 0x7F) as usize) * multiplier;
            if b[0] & 0x80 == 0 {
                return Ok(value);
            }
            multiplier *= 128;
        }
        Err("非法的 MQTT 报文长度".to_string())
    }
}

fn append_string(out: &mut Vec<u8>, text: &str) {
    let bytes = text.as_bytes();
    let len = bytes.len().min(u16::MAX as usize);
    out.extend_from_slice(&(len as u16).to_be_bytes());
    out.extend_from_slice(&bytes[..len]);
}

fn encode_remaining_length(mut length: usize, out: &mut Vec<u8>) {
    loop {
        let mut byte = (length % 128) as u8;
        length /= 128;
        if length > 0 {
            byte |= 0x80;
        }
        out.push(byte);
        if length == 0 {
            break;
        }
    }
}

fn parse_publish(flags: u8, body: &[u8]) -> Option<(&str, &[u8])> {
    if body.len() < 2 {
        return None;
    }
    let topic_len = u16::from_be_bytes([body[0], body[1]]) as usize;
    if body.len() < 2 + topic_len {
        return None;
    }
    let topic = std::str::from_utf8(&body[2..2 + topic_len]).ok()?;
    let mut pos = 2 + topic_len;
    let qos = (flags >> 1) & 0x03;
    if qos > 0 {
        if body.len() < pos + 2 {
            return None;
        }
        pos += 2;
    }
    Some((topic, &body[pos..]))
}
