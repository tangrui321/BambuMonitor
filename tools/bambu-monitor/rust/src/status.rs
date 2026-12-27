use serde_json::{json, Map, Value};

fn obj(v: &Value) -> &Map<String, Value> {
    static EMPTY: std::sync::LazyLock<Map<String, Value>> = std::sync::LazyLock::new(Map::new);
    v.as_object().unwrap_or(&EMPTY)
}

fn get<'a>(v: &'a Value, key: &str) -> Option<&'a Value> {
    obj(v).get(key)
}

fn as_str(v: &Value) -> Option<&str> {
    v.as_str()
}

fn str_or(v: &Value, default: &str) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Null => default.to_string(),
        other => other.to_string(),
    }
}

fn as_f64(v: &Value) -> Option<f64> {
    match v {
        Value::Number(n) => n.as_f64(),
        Value::String(s) => s.trim().parse::<f64>().ok(),
        _ => None,
    }
}

fn as_i64(v: &Value) -> Option<i64> {
    as_f64(v).map(|x| x as i64)
}

fn as_i64_or(v: &Value, default: i64) -> i64 {
    as_i64(v).unwrap_or(default)
}

fn round1(x: f64) -> f64 {
    (x * 10.0).round() / 10.0
}

fn clamp_i(x: i64, lo: i64, hi: i64) -> i64 {
    x.max(lo).min(hi)
}

fn deep_merge(base: &Value, patch: &Value) -> Value {
    if let (Some(b), Some(p)) = (base.as_object(), patch.as_object()) {
        let mut out = b.clone();
        for (k, v) in p {
            if let (Some(bo), Some(po)) = (out.get(k).and_then(|x| x.as_object()), v.as_object()) {
                out.insert(k.clone(), deep_merge(&Value::Object(bo.clone()), &Value::Object(po.clone())));
            } else {
                out.insert(k.clone(), v.clone());
            }
        }
        Value::Object(out)
    } else {
        patch.clone()
    }
}

pub fn merge_report(raw: &mut Value, incoming: &Value) {
    if !raw.is_object() {
        *raw = json!({"print": {}, "info": {}});
    }
    let merged = deep_merge(raw, incoming);
    *raw = merged;
}

fn packed_temp(v: &Value) -> Option<(i64, i64)> {
    let n = as_i64(v)?;
    if n < 0 {
        return None;
    }
    Some((n & 0xFFFF, (n >> 16) & 0xFFFF))
}

fn hex_color(v: &Value) -> String {
    let s = match v.as_str() {
        Some(s) => s.trim().trim_start_matches('#').to_string(),
        None => return String::new(),
    };
    if s.len() < 6 || s.len() > 8 || !s.chars().all(|c| c.is_ascii_hexdigit()) {
        return String::new();
    }
    s[..6].to_uppercase()
}

fn parse_wifi(v: &Value) -> Option<i64> {
    match v {
        Value::Number(n) => n.as_i64(),
        Value::String(s) => {
            let bytes = s.as_bytes();
            let mut i = 0;
            while i < bytes.len() {
                if bytes[i] == b'-' || bytes[i].is_ascii_digit() {
                    let start = i;
                    if bytes[i] == b'-' { i += 1; }
                    while i < bytes.len() && bytes[i].is_ascii_digit() { i += 1; }
                    if i > start {
                        return s[start..i].parse::<i64>().ok();
                    }
                } else {
                    i += 1;
                }
            }
            None
        }
        _ => None,
    }
}

fn clean_task_name(raw_name: &Value, gcode_file: &str) -> String {
    let text = raw_name.as_str().unwrap_or("").trim().to_string();
    if !text.is_empty() && !text.contains('\u{FFFD}') && text.chars().all(|c| !c.is_control()) {
        return text;
    }
    let base = gcode_file.rsplit('/').next().unwrap_or("").trim().to_string();
    if !base.is_empty() {
        return base;
    }
    if !text.is_empty() { "打印任务".to_string() } else { String::new() }
}

fn detect_model_short(raw: &Value, cfg_model: &str) -> String {
    let info = get(raw, "info").cloned().unwrap_or(Value::Null);
    let p = get(raw, "print").cloned().unwrap_or(Value::Null);
    let mut names: Vec<String> = vec![cfg_model.to_string()];
    if let Some(s) = as_str(get(&info, "machine").unwrap_or(&Value::Null)) {
        names.push(s.to_string());
    }
    if let Some(mods) = get(&info, "module").and_then(|v| v.as_array()) {
        for m in mods {
            if as_str(get(m, "name").unwrap_or(&Value::Null)) == Some("ota") {
                names.push(str_or(get(m, "product_name").unwrap_or(&Value::Null), ""));
            }
        }
    }
    if let Some(s) = as_str(get(&p, "model_id").unwrap_or(&Value::Null)) {
        names.push(s.to_string());
    }
    const CODES: &[&str] = &[
        "H3C", "P3C", "X2D", "H2D", "H2C", "H2S", "P2S", "P1S", "P1P", "X1E",
        "X1 CARBON", "A1 MINI", "A2L", "A1",
    ];
    for text in names {
        let upper = text.to_uppercase();
        for code in CODES {
            if upper.contains(code) || (*code == "H3C" && upper.contains("N10")) {
                return if *code == "H3C" { "H3C".to_string() } else { (*code).to_string() };
            }
        }
    }
    if get(&p, "device").and_then(|d| get(d, "airduct")).is_some() {
        return "H3C".to_string();
    }
    String::new()
}

fn hex_or_int(v: &Value) -> i64 {
    if let Some(n) = as_i64(v) {
        return n;
    }
    let s = str_or(v, "");
    let s = s.trim();
    i64::from_str_radix(s, 16).unwrap_or(0)
}

fn normalize_ams(p: &Value) -> Value {
    let raw = match get(p, "ams") {
        Some(v) if v.is_object() => v,
        _ => return json!({"units": [], "external_spool": null, "active": null, "loaded_count": 0, "slot_count": 0, "tray_now": null}),
    };
    let tray_now = as_i64(get(raw, "tray_now").unwrap_or(&Value::Null));
    let exist_bits = hex_or_int(get(raw, "tray_exist_bits").unwrap_or(&Value::Null));
    let mut units = Vec::new();
    let mut active: Option<Value> = None;
    let list = get(raw, "ams").and_then(|v| v.as_array()).cloned().unwrap_or_default();
    for (unit_index, unit) in list.iter().enumerate() {
        if !unit.is_object() { continue; }
        let unit_id = as_i64(get(unit, "id").unwrap_or(&Value::Null)).unwrap_or(unit_index as i64);
        let mut by_id: std::collections::BTreeMap<i64, Value> = std::collections::BTreeMap::new();
        if let Some(trays) = get(unit, "tray").and_then(|v| v.as_array()) {
            for (position, tray) in trays.iter().enumerate() {
                if tray.is_object() {
                    let slot_id = as_i64_or(get(tray, "id").unwrap_or(&Value::Null), position as i64);
                    by_id.insert(slot_id, tray.clone());
                }
            }
        }
        if by_id.is_empty() { continue; }
        let max_id = *by_id.keys().next_back().unwrap_or(&0);
        let cap = if unit_id < 16 { 16 } else { 9 };
        let slot_count = (max_id + 1).max(4).min(cap);
        let info_raw = str_or(get(unit, "info").unwrap_or(&Value::Null), "");
        let low_nibble = info_raw.trim().parse::<i64>().ok().map(|n| n & 0xF);
        let unit_name = if unit_id == 32 || low_nibble == Some(6) {
            "AMS 3H".to_string()
        } else if low_nibble == Some(7) {
            "AMS-B".to_string()
        } else if low_nibble == Some(4) {
            "AMS HT".to_string()
        } else if unit_id < 16 {
            format!("AMS {}", unit_id + 1)
        } else {
            format!("AMS {}", unit_id)
        };
        let mut slots = Vec::new();
        for slot_id in 0..slot_count {
            let tray = by_id.get(&slot_id).cloned().unwrap_or(Value::Null);
            let material = str_or(get(&tray, "tray_type").unwrap_or(&Value::Null), "");
            let physical_bit = if unit_id >= 16 {
                if unit_id == 32 { Some(28 + slot_id) } else { None }
            } else if unit_id < 4 {
                Some(unit_id * 4 + slot_id)
            } else {
                None
            };
            let present = if let Some(bit) = physical_bit {
                if exist_bits != 0 { ((exist_bits >> bit) & 1) != 0 } else { !material.is_empty() }
            } else {
                !material.is_empty()
            };
            let mut color = hex_color(get(&tray, "tray_color").unwrap_or(&Value::Null));
            if color.is_empty() {
                if let Some(cols) = get(&tray, "cols").and_then(|v| v.as_array()) {
                    if let Some(first) = cols.first() {
                        color = hex_color(first);
                    }
                }
            }
            let remain = as_i64_or(get(&tray, "remain").unwrap_or(&Value::Null), -1);
            let remain_g = as_f64(get(&tray, "remain_g").unwrap_or(&Value::Null));
            let is_active = present && match tray_now {
                Some(tn) if unit_id >= 16 => tn == slot_id,
                Some(tn) if unit_id < 16 => tn == unit_id * 4 + slot_id,
                _ => false,
            };
            if is_active && active.is_none() {
                active = Some(json!({"unit": unit_id, "slot": slot_id}));
            }
            slots.push(json!({
                "slot": slot_id, "number": slot_id + 1, "present": present,
                "type": if present { material.clone() } else { String::new() },
                "color": if present { color } else { String::new() },
                "remain": if present && (0..=100).contains(&remain) { Some(remain) } else { None },
                "remain_g": if present && remain_g.map_or(false, |g| g >= 0.0) { remain_g.map(round1) } else { None },
                "active": is_active,
                "print_status": as_i64(get(&tray, "print_status").unwrap_or(&Value::Null)),
                "brand": if present { str_or(get(&tray, "tray_sub_brands").unwrap_or(&Value::Null), "") } else { String::new() },
                "name": if present { str_or(get(&tray, "tray_id_name").unwrap_or(&Value::Null), "") } else { String::new() },
                "nozzle_min": as_i64(get(&tray, "nozzle_temp_min").unwrap_or(&Value::Null)),
                "nozzle_max": as_i64(get(&tray, "nozzle_temp_max").unwrap_or(&Value::Null)),
                "drying_temp": as_f64(get(&tray, "drying_temp").unwrap_or(&Value::Null)),
                "drying_time": as_f64(get(&tray, "drying_time").unwrap_or(&Value::Null))
            }));
        }
        let mut zones = Vec::new();
        if let Some(zone_list) = get(unit, "zone_info").and_then(|v| v.as_array()) {
            for (zi, zone) in zone_list.iter().enumerate() {
                if !zone.is_object() { continue; }
                let dry_time = as_i64_or(get(zone, "dry_time").unwrap_or(&Value::Null), 0);
                zones.push(json!({
                    "index": as_i64_or(get(zone, "zone_id").unwrap_or(&Value::Null), zi as i64),
                    "temp": as_f64(get(zone, "temp").unwrap_or(&Value::Null)),
                    "humidity": as_f64(get(zone, "humidity").unwrap_or(&Value::Null)),
                    "humidity_raw": as_f64(get(zone, "humidity_raw").unwrap_or(&Value::Null)),
                    "dry_time": dry_time,
                    "drying": dry_time > 0,
                    "dry_setting": get(zone, "dry_setting").cloned().unwrap_or(json!({})),
                    "zone_slots": get(zone, "zone_slots").and_then(|v| v.as_array()).cloned().unwrap_or_default()
                }));
            }
        }
        units.push(json!({
            "unit": unit_id, "name": unit_name, "slots": slots, "zones": zones,
            "firmware": str_or(get(unit, "firmware").unwrap_or(&Value::Null), ""),
            "info": info_raw
        }));
    }
    let mut external = None;
    if let Some(vt) = get(raw, "vt_tray") {
        let mat = str_or(get(vt, "tray_type").unwrap_or(&Value::Null), "");
        if !mat.is_empty() {
            external = Some(json!({
                "type": mat,
                "color": hex_color(get(vt, "tray_color").unwrap_or(&Value::Null)),
                "remain": as_i64_or(get(vt, "remain").unwrap_or(&Value::Null), -1),
                "name": str_or(get(vt, "tray_id_name").unwrap_or(&Value::Null), "")
            }));
        }
    }
    let loaded = units.iter().map(|u| {
        u.get("slots").and_then(|v| v.as_array()).map(|arr| arr.iter().filter(|s| s.get("present").and_then(|x| x.as_bool()).unwrap_or(false)).count()).unwrap_or(0)
    }).sum::<usize>();
    let total = units.iter().map(|u| u.get("slots").and_then(|v| v.as_array()).map(|a| a.len()).unwrap_or(0)).sum::<usize>();
    json!({
        "units": units, "external_spool": external, "active": active,
        "loaded_count": loaded, "slot_count": total, "tray_now": tray_now
    })
}

fn normalize_h3c_fans(p: &Value, device: &Value, fans: &mut Map<String, Value>) -> (bool, Option<Value>) {
    let airduct = match get(device, "airduct") {
        Some(v) if v.is_object() => v,
        _ => {
            let gear = as_i64(get(p, "fan_gear").unwrap_or(&Value::Null)).unwrap_or(0);
            let legacy = [
                ("part", "cooling_fan_speed", "模型冷却风扇", 1, "part"),
                ("aux", "big_fan1_speed", "辅助风扇", 2, "aux"),
                ("chamber", "big_fan2_speed", "腔体风扇", 3, "chamber"),
            ];
            for (key, field, label, index, role) in legacy {
                let pct = if gear > 0 {
                    let shift = if key == "part" { 0 } else if key == "aux" { 8 } else { 16 };
                    Some((((gear >> shift) & 0xFF) as f64 / 255.0 * 100.0).round() as i64)
                } else {
                    as_f64(get(p, field).unwrap_or(&Value::Null)).map(|n| (n * 100.0 / 15.0).round() as i64)
                };
                let percent = pct.map(|x| clamp_i(x, 0, 100)).unwrap_or(0);
                fans.insert(key.to_string(), json!({
                    "key": key, "label": label, "index": index, "percent": percent,
                    "controllable": true, "role": role, "note": "由固件反馈"
                }));
            }
            return (false, None);
        }
    };
    const SPECS: &[(i64, &str, &str, i64, bool, &str, &str)] = &[
        (16, "part", "模型冷却风扇", 1, false, "part_cooling", "由切片/固件自动调节"),
        (32, "right_aux", "右侧辅助风扇", 2, true, "auxiliary", "冷却时辅助散热"),
        (48, "exhaust", "排风风扇", 3, false, "exhaust", "由气流模式自动调节"),
        (160, "left_aux", "左侧辅助风扇", 10, true, "auxiliary", "冷却时辅助散热"),
        (240, "chamber", "腔体循环风扇", 15, true, "chamber", "腔体气流循环"),
    ];
    if let Some(parts) = get(airduct, "parts").and_then(|v| v.as_array()) {
        for part in parts {
            if !part.is_object() { continue; }
            let raw_id = as_i64(get(part, "id").unwrap_or(&Value::Null));
            let spec = SPECS.iter().find(|s| Some(s.0) == raw_id);
            if let Some((id, key, label, index, controllable, role, note)) = spec {
                let state_val = as_i64_or(get(part, "state").unwrap_or(&Value::Null), 0);
                let percent = clamp_i(state_val & 0xFF, 0, 100);
                fans.insert((*key).to_string(), json!({
                    "key": key, "label": label, "index": index, "percent": percent,
                    "controllable": controllable, "role": role, "note": note,
                    "raw_id": id, "raw_state": state_val,
                    "is_target": as_i64(get(part, "tar_state").unwrap_or(&Value::Null)) == Some(state_val)
                }));
            }
        }
    }
    let mode_id = as_i64_or(get(airduct, "modeCur").unwrap_or(&Value::Null), 0);
    let mode_label = match mode_id {
        0 => "冷却过滤模式".to_string(),
        1 => "加热内循环模式".to_string(),
        _ => format!("模式 {}", mode_id),
    };
    (true, Some(json!({"id": mode_id, "label": mode_label})))
}

pub fn normalize(
    raw: &Value,
    cfg_serial: &str,
    cfg_ip: &str,
    cfg_name: &str,
    cfg_model: &str,
) -> Value {
    let _ = (cfg_serial, cfg_ip, cfg_name);
    let raw = if raw.is_object() { raw } else { &Value::Null };
    let p = get(raw, "print").cloned().unwrap_or(json!({}));
    let info = get(raw, "info").cloned().unwrap_or(json!({}));
    let device = get(&p, "device").cloned().unwrap_or(json!({}));
    let model_short = detect_model_short(raw, cfg_model);
    let mut machine = String::new();
    let mut fw = String::new();
    let mut modules = Vec::new();
    if let Some(list) = get(&info, "module").and_then(|v| v.as_array()) {
        for m in list {
            if !m.is_object() { continue; }
            let name = str_or(get(m, "name").unwrap_or(&Value::Null), "");
            if name == "ota" {
                let product = str_or(get(m, "product_name").unwrap_or(&Value::Null), "");
                if !product.is_empty() { machine = product; }
                let sw = str_or(get(m, "sw_ver").unwrap_or(&Value::Null), "");
                if !sw.is_empty() { fw = sw; }
            }
            modules.push(json!({
                "name": name,
                "product": str_or(get(m, "product_name").unwrap_or(&Value::Null), ""),
                "hw": str_or(get(m, "hw_ver").unwrap_or(&Value::Null), ""),
                "sw": str_or(get(m, "sw_ver").unwrap_or(&Value::Null), ""),
                "visible": get(m, "visible").and_then(|v| v.as_bool()).unwrap_or(false)
            }));
        }
    }
    if let Some(s) = as_str(get(&info, "machine").unwrap_or(&Value::Null)) {
        if !s.is_empty() { machine = s.to_string(); }
    }
    if let Some(s) = as_str(get(&info, "version").unwrap_or(&Value::Null)) {
        if !s.is_empty() { fw = s.to_string(); }
    }
    if machine.is_empty() && !model_short.is_empty() {
        machine = format!("Bambu Lab {}", model_short);
    }
    let model_out = if model_short.is_empty() { cfg_model.to_string() } else { model_short.clone() };
    let state_raw = as_str(get(&p, "gcode_state").unwrap_or(&Value::Null)).unwrap_or("").to_string();
    let state_upper = state_raw.to_uppercase();
    let state = if !state_raw.is_empty() {
        match state_upper.as_str() {
            "PRINTING" => "RUNNING",
            "PAUSE" | "PAUSING" => "PAUSED",
            "FINISH" => "FINISHED",
            other => other,
        }.to_string()
    } else if get(&p, "gcode_state").is_some() || !obj(&p).is_empty() {
        "UNKNOWN".to_string()
    } else {
        "IDLE".to_string()
    };
    let mut nozzle_now = as_f64(get(&p, "nozzle_temper").unwrap_or(&Value::Null)).unwrap_or(0.0);
    let mut nozzle_target = as_f64(get(&p, "nozzle_target_temper").unwrap_or(&Value::Null)).unwrap_or(0.0);
    if let Some(extruders) = get(&device, "extruder").and_then(|v| get(v, "info")).and_then(|v| v.as_array()) {
        let entry = extruders.iter().find(|e| as_i64(get(e, "id").unwrap_or(&Value::Null)) == Some(0))
            .or_else(|| extruders.iter().find(|e| e.is_object()));
        if let Some(entry) = entry {
            if let Some((now, target)) = packed_temp(get(entry, "temp").unwrap_or(&Value::Null)) {
                if now <= 400 && target <= 400 {
                    nozzle_now = now as f64;
                    nozzle_target = target as f64;
                }
            }
        }
    }
    let mut bed_now = as_f64(get(&p, "bed_temper").unwrap_or(&Value::Null)).unwrap_or(0.0);
    let mut bed_target = as_f64(get(&p, "bed_target_temper").unwrap_or(&Value::Null)).unwrap_or(0.0);
    if let Some(bed_packed) = get(&device, "bed").and_then(|v| get(v, "info")).and_then(|v| get(v, "temp")) {
        if let Some((now, target)) = packed_temp(bed_packed) {
            if now <= 250 && target <= 250 {
                bed_now = now as f64;
                bed_target = target as f64;
            }
        }
    }
    let mut chamber_now = as_f64(get(&p, "chamber_temper").unwrap_or(&Value::Null));
    let mut chamber_target = as_f64(get(&p, "ctt").unwrap_or(&Value::Null));
    if let Some(ctc_packed) = get(&device, "ctc").and_then(|v| get(v, "info")).and_then(|v| get(v, "temp")) {
        if let Some((now, target)) = packed_temp(ctc_packed) {
            if now <= 250 && target <= 150 {
                chamber_now = Some(now as f64);
                chamber_target = Some(target as f64);
            }
        }
    }
    let has_chamber = chamber_now.is_some()
        || matches!(model_short.as_str(), "H3C" | "P3C" | "H2D" | "H2C" | "X1E" | "X1 CARBON");
    if has_chamber && chamber_now.is_none() {
        chamber_now = Some(0.0);
    }
    let mut hotends = Vec::new();
    let mut active_hotend: Option<Value> = None;
    if let Some(nozzle_info) = get(&device, "nozzle").and_then(|v| get(v, "info")).and_then(|v| v.as_array()) {
        for entry in nozzle_info {
            if !entry.is_object() { continue; }
            let raw_id = as_i64_or(get(entry, "id").unwrap_or(&Value::Null), 0);
            let addr = as_i64(get(entry, "addr_id").unwrap_or(&Value::Null));
            let (now, target) = packed_temp(get(entry, "temp").unwrap_or(&Value::Null)).unwrap_or((0, 0));
            let mounted = raw_id < 16;
            let slot = addr.unwrap_or(raw_id);
            let item = json!({
                "id": raw_id, "slot": slot, "label": format!("喷头 {:02}", slot + 1),
                "mounted": mounted, "now": now, "target": target,
                "diameter": as_f64(get(entry, "diameter").unwrap_or(&Value::Null)).unwrap_or(0.4),
                "type": str_or(get(entry, "type").unwrap_or(&Value::Null), ""),
                "color": hex_color(get(entry, "color_m").unwrap_or(&Value::Null)),
                "material": str_or(get(entry, "fila_id").unwrap_or(&Value::Null), ""),
                "wear": as_f64(get(entry, "wear").unwrap_or(&Value::Null)).unwrap_or(0.0),
                "print_time": as_i64_or(get(entry, "p_t").unwrap_or(&Value::Null), 0),
                "status": as_i64_or(get(entry, "stat").unwrap_or(&Value::Null), 0),
                "serial": str_or(get(entry, "sn").unwrap_or(&Value::Null), ""),
                "in_plan": false
            });
            if mounted && active_hotend.is_none() { active_hotend = Some(item.clone()); }
            hotends.push(item);
        }
        hotends.sort_by_key(|h| (h.get("slot").and_then(|v| v.as_i64()).unwrap_or(0), 0));
    }
    let planned_nozzles: Vec<i64> = get(&p, "print_nozzle_list")
        .and_then(|v| v.as_array())
        .map(|arr| arr.iter().filter_map(as_i64).collect())
        .unwrap_or_default();
    for h in &mut hotends {
        let slot = h.get("slot").and_then(|v| v.as_i64());
        if let Some(s) = slot {
            h["in_plan"] = json!(planned_nozzles.contains(&s));
        }
    }
    let mut fans = Map::new();
    let (native_fans, fan_mode) = normalize_h3c_fans(&p, &device, &mut fans);
    if let Some(hb_raw) = as_f64(get(&p, "heatbreak_fan_speed").unwrap_or(&Value::Null)) {
        let pct = clamp_i((hb_raw * 100.0 / 15.0).round() as i64, 0, 100);
        fans.insert("heatbreak".to_string(), json!({
            "key": "heatbreak", "label": "喉管散热风扇", "index": 0,
            "percent": pct, "controllable": false, "role": "heatbreak", "note": "仅监测 · 自动调速"
        }));
    }
    let mut lights = Map::new();
    if let Some(list) = get(&p, "lights_report").and_then(|v| v.as_array()) {
        for item in list {
            if !item.is_object() { continue; }
            let node = str_or(get(item, "node").unwrap_or(&Value::Null), "");
            if node.is_empty() { continue; }
            let mode = str_or(get(item, "mode").unwrap_or(&Value::Null), "unknown");
            let (key, label, ctl) = match node.as_str() {
                "chamber_light" => ("chamber", "舱内照明", true),
                "chamber_light2" => ("chamber2", "舱内照明 2", true),
                "work_light" => ("work", "工作状态灯", false),
                _ => (node.as_str(), node.as_str(), false),
            };
            lights.insert(key.to_string(), json!({
                "key": key, "node": node, "label": label, "mode": mode,
                "on": mode == "on", "lit": mode == "on" || mode == "flashing", "controllable": ctl
            }));
        }
    }
    let gcode_file = str_or(get(&p, "gcode_file").unwrap_or(&Value::Null), "");
    let task = clean_task_name(get(&p, "subtask_name").unwrap_or(&Value::Null), &gcode_file);
    let hms_list = get(&p, "hms").and_then(|v| v.as_array()).cloned().unwrap_or_default();
    let hms_total = hms_list.len();
    let mut hms = Vec::new();
    for item in hms_list.iter().take(64) {
        if item.is_object() {
            hms.push(json!({
                "attr": as_i64_or(get(item, "attr").unwrap_or(&Value::Null), 0),
                "code": as_i64_or(get(item, "code").unwrap_or(&Value::Null), 0),
                "msg": str_or(get(item, "msg").unwrap_or(&Value::Null), "")
            }));
        }
    }
    let progress = clamp_i(
        as_i64(get(&p, "mc_percent").unwrap_or(&Value::Null))
            .or_else(|| as_i64(get(&p, "percent").unwrap_or(&Value::Null)))
            .unwrap_or(0),
        0, 100,
    );
    let remaining = as_i64(get(&p, "mc_remaining_time").unwrap_or(&Value::Null))
        .or_else(|| as_i64(get(&p, "remain_time").unwrap_or(&Value::Null)));
    let layer = as_i64_or(get(&p, "layer_num").unwrap_or(&Value::Null), 0);
    let layers = as_i64_or(get(&p, "total_layer_num").unwrap_or(&Value::Null), 0);
    let speed_level = as_i64_or(get(&p, "spd_lvl").unwrap_or(&Value::Null), 0);
    let speed_mag = as_i64_or(get(&p, "spd_mag").unwrap_or(&Value::Null), 0);
    let is_native = matches!(model_short.as_str(), "H3C" | "P3C") || native_fans;
    let (nozzle_max, bed_max, chamber_max, chamber_min_heat) = if matches!(model_short.as_str(), "H3C" | "P3C") {
        (350, 120, 65, 40)
    } else {
        (300, 110, 60, 40)
    };
    let ams_normalized = normalize_ams(&p);
    let ams_units = ams_normalized.get("units").and_then(|v| v.as_array()).cloned().unwrap_or_default();
    let chamber_display = has_chamber
        && (is_native || chamber_now.unwrap_or(0.0) > 0.5 || chamber_target.is_some());
    let ipcam = get(&p, "ipcam").cloned().unwrap_or(json!({}));
    let current_cam = get(&ipcam, "current_liveview").and_then(|v| v.as_i64());
    let supported_ids: Vec<i64> = get(&ipcam, "support_liveview_cams")
        .and_then(|v| v.as_array())
        .map(|arr| arr.iter().filter_map(as_i64).collect())
        .unwrap_or_default();
    let cam_defs: &[(i64, &str, &str)] = &[(4, "chamber", "舱内摄像头"), (5, "birdseye", "俯视摄像头")];
    let mut camera_options = Vec::new();
    let mut current_key: Option<String> = None;
    for (id, key, label) in cam_defs {
        if supported_ids.contains(id) {
            camera_options.push(json!({"id": id, "key": key, "label": label, "active": current_cam == Some(*id)}));
        }
        if current_cam == Some(*id) {
            current_key = Some((*key).to_string());
        }
    }
    let camera_switchable = is_native && camera_options.len() >= 2 && current_key.is_some();
    let rtsp_url = str_or(get(&ipcam, "rtsp_url").unwrap_or(&Value::Null), "");
    let liveview = get(&ipcam, "liveview_preview").and_then(|v| v.as_bool()).unwrap_or(false);
    let fan_channels = if is_native {
        json!({"right_aux": 2, "left_aux": 10, "chamber": 15})
    } else {
        json!({"part": 1, "aux": 2, "chamber": 3})
    };
    let light_channels: Vec<String> = lights.iter()
        .filter(|(_, v)| v.get("controllable").and_then(|x| x.as_bool()).unwrap_or(false))
        .map(|(k, _)| k.clone())
        .collect();
    let caps_ams_feed = is_native && ams_units.iter().any(|u| u.get("unit").and_then(|v| v.as_i64()) == Some(32));
    let safe_thermal = matches!(state.as_str(), "IDLE" | "FINISHED" | "FAILED");
    let chamber_cap = if chamber_display { chamber_max } else { 0 };
    json!({
        "has_data": !obj(&p).is_empty(),
        "state": state,
        "state_raw": if state_raw.is_empty() { state.clone() } else { state_raw },
        "progress": progress,
        "remaining_minutes": remaining,
        "layer": layer,
        "layers": layers,
        "task": task,
        "gcode_file": gcode_file,
        "plate": as_i64_or(get(&p, "plate_idx").unwrap_or(&Value::Null), 0),
        "plate_id": as_i64_or(get(&p, "plate_id").unwrap_or(&Value::Null), 0),
        "nozzle": {"now": round1(nozzle_now), "target": round1(nozzle_target)},
        "bed": {"now": round1(bed_now), "target": round1(bed_target)},
        "chamber": if chamber_display {
            Some(json!({"now": round1(chamber_now.unwrap_or(0.0)), "target": round1(chamber_target.unwrap_or(0.0))}))
        } else { None },
        "speed_level": speed_level,
        "speed_mag": speed_mag,
        "wifi": parse_wifi(get(&p, "wifi_signal").unwrap_or(&Value::Null)),
        "fans": fans,
        "fan_mode": fan_mode,
        "native_fans": native_fans,
        "lights": lights,
        "ams": ams_normalized,
        "hotends": hotends,
        "active_hotend": active_hotend,
        "planned_nozzles": planned_nozzles,
        "hms": hms,
        "hms_total": hms_total,
        "print_error": as_i64_or(get(&p, "print_error").unwrap_or(&Value::Null), 0),
        "mc_error": as_i64_or(get(&p, "mc_err").unwrap_or(&Value::Null), 0),
        "fail_reason": str_or(get(&p, "fail_reason").unwrap_or(&Value::Null), "0"),
        "fw": fw,
        "machine": machine,
        "model": model_out,
        "platform": if is_native { "h3c" } else { "legacy" },
        "rtsp_url": rtsp_url,
        "liveview": liveview,
        "cameras": {
            "current": current_cam,
            "current_key": current_key,
            "options": camera_options,
            "switchable": camera_switchable
        },
        "modules": modules,
        "device_type": as_i64(get(&device, "type").unwrap_or(&Value::Null)),
        "storage": get(&device, "storage").and_then(|v| v.as_array()).cloned().unwrap_or_default(),
        "nozzle_diameter": str_or(get(&p, "nozzle_diameter").unwrap_or(&Value::Null), ""),
        "limits": {"nozzle_max": nozzle_max, "bed_max": bed_max, "chamber_max": chamber_max, "chamber_min_heat": chamber_min_heat},
        "capabilities": {
            "temperature": is_native,
            "fan": is_native,
            "light": lights.contains_key("chamber"),
            "ams_feed": caps_ams_feed,
            "liveview_switch": camera_switchable,
            "nozzle_max": nozzle_max,
            "bed_max": bed_max,
            "chamber_max": chamber_cap,
            "chamber_min_heat": chamber_min_heat,
            "thermal_unlocked": safe_thermal,
            "fan_channels": fan_channels,
            "light_channels": light_channels
        }
    })
}
