/* Bambu Deck front-end — zero dependencies, offline-friendly, LAN-only. */
(function () {
  'use strict';

  const $ = function (sel, root) { return (root || document).querySelector(sel); };
  const $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  const CIRC = 414.69;
  const SPEED_NAMES = { 1: '静音', 2: '标准', 3: '运动', 4: '狂暴' };
  const SPEED_MAG = { 1: '50%', 2: '100%', 3: '125%', 4: '166%' };
  const STATE_UI = {
    RUNNING: ['running', '打印中'], PAUSED: ['paused', '已暂停'], PAUSING: ['paused', '暂停中'],
    IDLE: ['idle', '空闲待命'], FINISHED: ['finished', '打印完成'], FAILED: ['failed', '打印异常'],
    PREPARE: ['prepare', '准备中'], SLICING: ['prepare', '切片中'], UNKNOWN: ['idle', '等待上报']
  };
  const VIEW_META = {
    overview: ['WORKSPACE / 01', '总览', '实时画面与打印舱状态'],
    control: ['WORKSPACE / 02', '控制中心', '温度 · 手动风速 · 舱内照明 · 任务节奏'],
    live: ['WORKSPACE / 03', '直播输出', '给 OBS 与直播软件的标准视频接口']
  };
  const S = {
    data: null, serial: localStorage.getItem('bambu-deck.serial') || null, view: 'overview', online: true,
    polling: false, cameraAttached: null, cameraRetryUntil: 0, cameraSwitchPending: null,
    decodeMode: localStorage.getItem('bambu-deck.camera.decode') === 'mjpeg' ? 'mjpeg' : 'original', rawCam: null, rawFailures: 0,
    nativeCam: null, nativeFailKey: '', nativeFailUntil: 0,
    cameraPlayRequested: false, cameraPosterReady: false,
    drafts: { temp: {}, fan: {} }, materialSig: '', materialSlot: null, deviceSig: '', fanSig: '',
    actionBusy: {}, confirmResolve: null, scanResults: null, scanning: false, modernAmsSlot: null,
    notify: loadNotify(), notifyPrev: {}, history: { data: null, at: 0, loading: false, err: '' }
  };

  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function icon(name, cls) { return '<svg class="ico ' + (cls || '') + '"><use href="#i-' + name + '"></use></svg>'; }
  function setText(id, text) { const el = document.getElementById(id); if (el) el.textContent = text == null ? '—' : String(text); }
  function show(el, visible) { if (el) el.classList.toggle('hidden', !visible); }
  function pad2(n) { return String(n).padStart(2, '0'); }
  function clamp(n, lo, hi) { return Math.max(lo, Math.min(hi, n)); }
  function fmtTemp(n) {
    if (n == null || !isFinite(Number(n))) return '—';
    const v = Math.round(Number(n) * 10) / 10;
    return Number.isInteger(v) ? String(v) : v.toFixed(1);
  }
  function fmtInt(n) { return n == null || !isFinite(Number(n)) ? '—' : String(Math.round(Number(n))); }
  function fmtDuration(minutes) {
    if (minutes == null || !isFinite(Number(minutes))) return '—';
    const total = Math.max(0, Math.round(Number(minutes)));
    if (!total) return '0 分钟';
    const h = Math.floor(total / 60), m = total % 60;
    if (h > 0) return h + ' 小时' + (m ? ' ' + m + ' 分' : '');
    return m + ' 分钟';
  }
  function clockHM(d) { return pad2(d.getHours()) + ':' + pad2(d.getMinutes()); }
  function etaText(minutes) { return clockHM(new Date(Date.now() + Number(minutes) * 60000)); }
  function stateUI(s, p) {
    if (!p.connected && (p.service_state === 'network_error' || p.service_state === 'auth_error')) return ['failed', p.service_state === 'auth_error' ? '访问码错误' : '连接中断'];
    if (!p.connected && p.service_state === 'config_error') return ['failed', '需要配置'];
    return STATE_UI[s.state] || ['idle', s.state || '等待上报'];
  }
  function toast(message, type) {
    type = type || 'info';
    const stack = $('#toastStack');
    const node = document.createElement('div');
    node.className = 'toast ' + type;
    const icoName = type === 'success' ? 'check' : type === 'error' ? 'info' : 'info';
    node.innerHTML = icon(icoName);
    const span = document.createElement('span'); span.textContent = message; node.appendChild(span);
    stack.appendChild(node);
    while (stack.children.length > 4) stack.removeChild(stack.firstChild);
    setTimeout(function () { node.classList.add('is-leaving'); setTimeout(function () { if (node.parentNode) node.parentNode.removeChild(node); }, 230); }, type === 'error' ? 5200 : 3600);
  }
  async function api(path, opts) {
    const res = await fetch(path, Object.assign({ cache: 'no-store' }, opts || {}));
    let data = {};
    try { data = await res.json(); } catch (e) { data = {}; }
    if (!res.ok) { const err = new Error(data.error || ('请求失败（HTTP ' + res.status + '）')); err.status = res.status; throw err; }
    return data;
  }
  async function post(path, body) {
    return api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
  }
  function features() { return (S.data && S.data.app && S.data.app.features) || { camera: true, control: true }; }
  function getPrinter() { return S.data && S.serial ? S.data.printers.find(function (x) { return x.serial === S.serial; }) || null : null; }

  /* ───────── clock & theme ───────── */
  function updateClock() {
    const d = new Date();
    setText('clockTime', clockHM(d));
    setText('clockDate', (d.getMonth() + 1) + '月' + d.getDate() + '日 · 周' + '日一二三四五六'.charAt(d.getDay()));
  }
  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('bambu-deck.theme.studio', theme);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = theme === 'light' ? '#eef0f1' : '#141414';
  }

  /* ───────── mobile sidebar & views ───────── */
  function closeSidebar() { document.body.classList.remove('sidebar-open'); }
  function setView(view, skipFetch) {
    if (!VIEW_META[view]) view = 'overview';
    const bm = (S.data && S.data.app && S.data.app.media) || {};
    if (view === 'live' && !bm.ffmpeg) view = 'overview';
    if (view !== 'overview' && S.data && !getPrinter()) view = 'overview';
    S.view = view;
    document.documentElement.dataset.view = view;
    localStorage.setItem('bambu-deck.view', view);
    $$('.nav-item').forEach(function (b) { b.classList.toggle('is-active', b.dataset.view === view); });
    $$('.view').forEach(function (v) { v.classList.toggle('is-active', v.id === 'view-' + view); });
    setText('pageEyebrow', VIEW_META[view][0]); setText('pageTitle', VIEW_META[view][1]); setText('pageSub', VIEW_META[view][2]);
    $('#views').scrollTop = 0;
    closeSidebar();
    // v3.9: only the active view is rendered per poll, so refresh it immediately on navigation.
    if (S.data && !skipFetch) renderAll();
  }

  /* ───────── state polling ───────── */
  async function refreshState(silent) {
    if (S.polling) return;
    S.polling = true;
    const ctrl = new AbortController();
    const timer = setTimeout(function () { ctrl.abort(); }, 4500);
    try {
      const res = await fetch('/api/state', { cache: 'no-store', signal: ctrl.signal });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const data = await res.json();
      const wasOffline = !S.online;
      S.data = data; S.online = true;
      try { checkNotifyEvents(data); } catch (e) {}
      show($('#offlineRibbon'), false);
      const backendMedia = (data.app && data.app.media) || {};
      const isNas = !!backendMedia.ffmpeg;
      $$('.nav-item[data-view="live"]').forEach(function (b) { b.hidden = !isNas; });
      if (S.view === 'live' && !isNas) setView('overview');
      if (wasOffline && !silent) toast(isNas ? '已重新连接 NAS 服务' : '已重新连接本地服务', 'success');
      if (!$('#sealDot').classList.contains('is-bad')) $('#sealDot').style.background = '';
      const printers = data.printers || [];
      if (!S.serial || !printers.some(function (x) { return x.serial === S.serial; })) {
        selectDevice(printers.length ? printers[0].serial : null, true);
      }
      renderAll();
    } catch (e) {
      S.online = false;
      show($('#offlineRibbon'), true);
      const dot = $('#sealDot'); if (dot) { dot.style.background = '#ff737a'; dot.style.boxShadow = '0 0 9px rgba(255,115,122,.55)'; }
    } finally { clearTimeout(timer); S.polling = false; }
  }

  function selectDevice(serial, force) {
    if (!force && S.serial === serial) return;
    S.serial = serial;
    if (serial) localStorage.setItem('bambu-deck.serial', serial); else localStorage.removeItem('bambu-deck.serial');
    S.drafts = { temp: {}, fan: {} };
    S.cameraAttached = null; S.cameraRetryUntil = 0; S.cameraSwitchPending = null; S.cameraPlayRequested = false;
    clearCamera(); clearCameraPoster();
    S.materialSig = ''; S.materialSlot = null; S.fanSig = '';
    closeSidebar();
    renderAll();
  }

  /* ───────── devices list ───────── */
  function renderDevices() {
    const list = $('#deviceList'); if (!list || !S.data) return;
    const printers = S.data.printers || [];
    setText('deviceCount', printers.length);
    const sig = printers.map(function (p) { return [p.serial, p.name, p.model, p.service_state, p.connected, p.status.state, p.status.progress].join('|'); }).join('~') + '#' + (S.serial || '');
    if (sig === S.deviceSig) return;
    S.deviceSig = sig;
    list.textContent = '';
    printers.forEach(function (p) {
      const s = p.status || {}; const info = stateUI(s, p);
      const key = info[0] === 'failed' ? 'error' : (s.state === 'RUNNING' ? 'running' : info[0]);
      const btn = document.createElement('button'); btn.type = 'button'; btn.className = 'device-item' + (p.serial === S.serial ? ' is-active' : '');
      btn.dataset.serial = p.serial;
      const av = document.createElement('span'); av.className = 'device-avatar'; av.innerHTML = icon('printer');
      const dot = document.createElement('i'); dot.className = 'device-status-dot ' + key; av.appendChild(dot);
      const text = document.createElement('span'); text.className = 'device-info';
      const strong = document.createElement('strong'); strong.textContent = p.name || '未命名打印舱';
      const sub = document.createElement('span'); sub.textContent = (p.model || 'Bambu') + ' · ' + info[1];
      text.appendChild(strong); text.appendChild(sub); btn.appendChild(av); btn.appendChild(text);
      const progress = clamp(Number(s.progress) || 0, 0, 100);
      if (s.state === 'RUNNING' || s.state === 'PAUSED' || s.state === 'FINISHED') {
        const mini = document.createElement('span'); mini.className = 'device-mini';
        mini.innerHTML = '<svg viewBox="0 0 30 30"><circle class="track" cx="15" cy="15" r="11"></circle><circle class="val" cx="15" cy="15" r="11" stroke-dasharray="' + (2 * Math.PI * 11).toFixed(2) + '" stroke-dashoffset="' + (2 * Math.PI * 11 * (1 - progress / 100)).toFixed(2) + '"></circle></svg><b>' + Math.round(progress) + '</b>';
        btn.appendChild(mini);
      } else {
        const chev = document.createElement('svg'); chev.setAttribute('class', 'ico device-chev'); chev.innerHTML = '<use href="#i-chev"></use>'; btn.appendChild(chev);
      }
      list.appendChild(btn);
    });
  }

  /* ───────── camera ───────── */
  $('#cameraImage').addEventListener('error', function () {
    if (!S.cameraAttached) return;
    S.cameraAttached = null;
    this.removeAttribute('src');
    const p = getPrinter(); if (p && p.camera && p.camera.state === 'streaming') setTimeout(function () { refreshState(true); }, 650);
  });
function clearMjpeg() {
    S.cameraAttached = null;
    const img = $('#cameraImage'); if (img) img.removeAttribute('src');
  }
  function rawMseAvailable() {
    return typeof window.MediaSource !== 'undefined' && typeof window.MediaSource.isTypeSupported === 'function' && typeof window.fetch === 'function';
  }
  function nativeAvailable() {
    return typeof window.VideoDecoder !== 'undefined' && typeof window.EncodedVideoChunk !== 'undefined';
  }
  function stopNative() {
    const r = S.nativeCam; S.nativeCam = null;
    if (r) {
      r.dead = true;
      try { r.abort.abort(); } catch (e) { /* noop */ }
      try { if (r.reader) { const q = r.reader.cancel(); if (q && q.catch) q.catch(function () {}); } } catch (e) { /* noop */ }
      try { if (r.decoder && r.decoder.state !== 'closed') r.decoder.close(); } catch (e) { /* noop */ }
    }
    const nc = $('#cameraNative');
    if (nc) { nc.classList.remove('is-active'); try { nc.width = 0; nc.height = 0; } catch (e) { /* noop */ } }
  }
  function stopOriginal() {
    const r = S.rawCam; S.rawCam = null;
    stopNative();
    const video = $('#cameraOriginal');
    if (r) {
      r.dead = true;
      try { r.abort.abort(); } catch (e) { /* already aborted */ }
      try { var cancelling = r.reader ? r.reader.cancel() : null; if (cancelling && cancelling.catch) cancelling.catch(function () {}); } catch (e) { /* stream already closed */ }
      if (r.url) { try { URL.revokeObjectURL(r.url); } catch (e) { /* noop */ } }
      r.queue = []; r.buffer = new Uint8Array(0); r.sb = null; r.initParts = []; r.segmentParts = [];
      try { if (r.reader) r.reader.cancel().catch(function () {}); } catch (e) { /* noop */ }
    }
    if (video) { video.classList.remove('is-active'); video.pause(); video.removeAttribute('src'); try { video.load(); } catch (e) { /* noop */ } }
  }
  function clearCamera() { clearMjpeg(); stopOriginal(); }
  function currentCameraFrame() {
    const video = $('#cameraOriginal'), img = $('#cameraImage'), native = $('#cameraNative');
    if (native && native.classList.contains('is-active') && native.width > 0) return { source: native, w: native.width, h: native.height };
    if (video && video.classList.contains('is-active') && video.readyState >= 2 && video.videoWidth > 0) return { source: video, w: video.videoWidth, h: video.videoHeight };
    if (S.cameraAttached && img && img.naturalWidth > 0) return { source: img, w: img.naturalWidth, h: img.naturalHeight };
    return null;
  }
  function captureCameraPoster() {
    const frame = currentCameraFrame(), poster = $('#cameraPoster'); if (!frame || !poster) return false;
    try {
      poster.width = frame.w; poster.height = frame.h;
      poster.getContext('2d').drawImage(frame.source, 0, 0, frame.w, frame.h);
      S.cameraPosterReady = true; return true;
    } catch (e) { return false; }
  }
  function clearCameraPoster() {
    // A poster retains an uncompressed ~8 MB canvas bitmap; only keep it while paused.
    const poster = $('#cameraPoster');
    if (poster) { poster.width = 0; poster.height = 0; }
    S.cameraPosterReady = false;
  }
  function rawConcat(parts) {
    var total = 0, i; for (i = 0; i < parts.length; i++) total += parts[i].length;
    var out = new Uint8Array(total), off = 0; for (i = 0; i < parts.length; i++) { out.set(parts[i], off); off += parts[i].length; }
    return out;
  }
  function rawAvcCodec(init) {
    for (var i = 0; i + 8 < init.length; i++) {
      if (init[i] === 97 && init[i + 1] === 118 && init[i + 2] === 99 && init[i + 3] === 67) {
        var h = function (v) { return ('0' + v.toString(16)).slice(-2); };
        return 'avc1.' + h(init[i + 5]) + h(init[i + 6]) + h(init[i + 7]);
      }
    }
    return '';
  }
  function rawFail(r, message) {
    if (!r || r.dead) return;
    r.dead = true;
    if (S.rawCam !== r) return;
    S.rawCam = null;
    r.queue = []; r.buffer = new Uint8Array(0); r.initParts = []; r.segmentParts = []; r.sb = null;
    try { r.abort.abort(); } catch (e) { /* noop */ }
    try { var rc = r.reader ? r.reader.cancel() : null; if (rc && rc.catch) rc.catch(function () {}); } catch (e) { /* noop */ }
    try { if (r.url) URL.revokeObjectURL(r.url); } catch (e) { /* noop */ }
    const video = $('#cameraOriginal'); if (video) { video.classList.remove('is-active'); video.pause(); video.removeAttribute('src'); try { video.load(); } catch (e) { /* noop */ } }
    // A transient RTSP end/network hiccup retries the original stream twice before falling back.
    var fatal = /不支持|拒绝|无法|积压|MediaSource|解码器/.test(message);
    if (!fatal && (S.rawFailures || 0) < 2) {
      S.rawFailures = (S.rawFailures || 0) + 1;
      toast('原始视频流暂时中断，正在重新直连（' + S.rawFailures + '/2）…', 'info');
      setTimeout(function () { if (S.online) refreshState(true); }, 650);
      return;
    }
    S.decodeMode = 'mjpeg';
    toast('原始直通不可用：' + message + '；已自动切换兼容 MJPEG', 'error');
    if (S.online) refreshState(true);
  }
  function pumpRawQueue(r) {
    if (!r || r.dead || !r.sb || r.busy || r.sb.updating || !r.queue.length) return;
    // v3.9 memory: keep only ~18 compressed fragments; if decoding lags, drop the oldest queued fragments and stay live.
    if (r.queue.length > 18) {
      var drop = r.queue.length - 18;
      r.queue.splice(r.initQueued ? 1 : 0, drop);
    }
    var data = r.queue.shift(); if (r.initQueued) r.initQueued = false; r.busy = true;
    try { r.sb.appendBuffer(data); }
    catch (e) { r.busy = false; rawFail(r, e && e.name === 'QuotaExceededError' ? '视频缓冲不足' : '浏览器解码器拒绝了原始视频片段'); }
  }
  function rawAppended(r) {
    if (!r || r.dead || S.rawCam !== r) return;
    const video = $('#cameraOriginal');
    r.busy = false;
    if (video) {
      if (video.paused) video.play().catch(function () {});
      if (video.videoWidth > 0) { r.width = video.videoWidth; r.height = video.videoHeight; if (r.status !== 'playing') { r.status = 'playing'; S.rawFailures = 0; if (S.online) refreshState(true); } }
      // Keep only a small live window. MSE removes played media; a viewer that falls behind jumps to the live edge.
      try {
        var b = video.buffered;
        if (b.length && !r.sb.updating) {
          var start = b.start(0), end = b.end(b.length - 1), cur = video.currentTime;
          // Keep a smaller decoded window and reclaim already-played media (was 2.4s / 6s).
          if (end - cur > 1.25) video.currentTime = Math.max(start, end - 0.12);
          else if (cur - start > 2.5) { r.sb.remove(start, Math.max(start + 0.1, cur - 1.0)); return; }
        }
      } catch (e) { /* trimming is best-effort */ }
    }
    pumpRawQueue(r);
  }
  function rawSourceOpened(r, init) {
    r.opened.then(function () {
      if (r.dead) return;
      var codec = rawAvcCodec(init);
      if (!codec || !window.MediaSource.isTypeSupported('video/mp4; codecs="' + codec + '"')) throw new Error('当前浏览器不支持原始 H.264 档次 ' + (codec || '未知'));
      var sb = r.ms.addSourceBuffer('video/mp4; codecs="' + codec + '"');
      sb.mode = 'segments'; r.sb = sb; r.busy = false; r.codec = codec;
      sb.addEventListener('updateend', function () { rawAppended(r); });
      sb.addEventListener('error', function () { rawFail(r, '浏览器视频解码器错误'); });
      pumpRawQueue(r);
    }).catch(function (e) { rawFail(r, (e && e.message) || 'MSE 初始化失败'); });
  }
  function rawConsume(r) {
    while (!r.dead && r.buffer.length >= 8) {
      var dv = new DataView(r.buffer.buffer, r.buffer.byteOffset, r.buffer.byteLength);
      var size = dv.getUint32(0), header = 8;
      var type = String.fromCharCode(r.buffer[4], r.buffer[5], r.buffer[6], r.buffer[7]);
      if (size === 1) { if (r.buffer.length < 16) return; size = Number(dv.getBigUint64(8)); header = 16; }
      if (size < header || size > 64 * 1024 * 1024) throw new Error('原始 MP4 封装异常');
      if (r.buffer.length < size) return;
      var box = r.buffer.slice(0, size); r.buffer = r.buffer.slice(size);
      if (!r.hasInit) {
        r.initParts.push(box);
        if (type === 'moov') { r.hasInit = true; r.initQueued = true; var init = rawConcat(r.initParts); r.initParts = []; r.queue.push(init); rawSourceOpened(r, init); }
      } else {
        r.segmentParts.push(box);
        if (type === 'mdat') {
          r.queue.push(rawConcat(r.segmentParts)); r.segmentParts = [];
          pumpRawQueue(r);
        }
      }
    }
  }
  function nativeFail(r, message) {
    if (!r || r.dead) return;
    r.dead = true;
    if (S.nativeCam === r) S.nativeCam = null;
    if (S.rawCam === r) S.rawCam = null;
    try { r.abort.abort(); } catch (e) { /* noop */ }
    try { if (r.reader) { const q = r.reader.cancel(); if (q && q.catch) q.catch(function () {}); } } catch (e) { /* noop */ }
    try { if (r.decoder && r.decoder.state !== 'closed') r.decoder.close(); } catch (e) { /* noop */ }
    const nc = $('#cameraNative');
    if (nc) { nc.classList.remove('is-active'); try { nc.width = 0; nc.height = 0; } catch (e) { /* noop */ } }
    S.nativeFailKey = r.key || ''; S.nativeFailUntil = Date.now() + 5000;
    toast('原始画面接收失败：' + message + '；将自动重试', 'error');
    if (S.online) refreshState(true);
  }
  function startNative(p, key) {
    stopOriginal();
    const canvas = $('#cameraNative');
    if (!canvas || !nativeAvailable()) { S.nativeFailKey = key; S.nativeFailUntil = Date.now() + 5000; toast('当前浏览器不支持 WebCodecs，无法本机解码原始 H.264', 'error'); return; }
    var r = { native: true, key: key, serial: p.serial, abort: new AbortController(), decoder: null, reader: null, dead: false, status: 'connecting', width: 0, height: 0, buffer: new Uint8Array(0) };
    S.nativeCam = r; S.rawCam = r; S.nativeFailKey = ''; S.nativeFailUntil = 0;
    try {
      r.decoder = new VideoDecoder({
        output: function (frame) {
          if (r.dead || S.nativeCam !== r) { try { frame.close(); } catch (e) { /* noop */ } return; }
          try {
            if (canvas.width !== frame.displayWidth || canvas.height !== frame.displayHeight) { canvas.width = frame.displayWidth; canvas.height = frame.displayHeight; }
            canvas.getContext('2d').drawImage(frame, 0, 0, canvas.width, canvas.height);
            if (r.status !== 'playing' || r.width !== frame.displayWidth) {
              r.width = frame.displayWidth; r.height = frame.displayHeight; r.status = 'playing'; S.rawFailures = 0;
              if (S.online) refreshState(true);
            }
          } catch (e) { /* painting may fail during teardown */ }
          finally { try { frame.close(); } catch (e) { /* noop */ } }
        },
        error: function (ev) { nativeFail(r, (ev && ev.message) || '浏览器解码器错误'); }
      });
      fetch('/api/camera/native?serial=' + encodeURIComponent(p.serial) + '&t=' + Date.now(), { cache: 'no-store', signal: r.abort.signal }).then(function (res) {
        if (!res.ok) { return res.json().catch(function () { return {}; }).then(function (d) { throw new Error(d.error || ('HTTP ' + res.status)); }); }
        if (!res.body || !res.body.getReader) throw new Error('浏览器不支持流式读取');
        r.reader = res.body.getReader();
        var codec = res.headers.get('X-Bambu-Video-Codec') || 'avc1.641029';
        try { r.decoder.configure({ codec: codec, optimizeForLatency: true }); }
        catch (e) { throw new Error('浏览器不支持 WebCodecs 解码 ' + codec); }
        function pull() {
          return r.reader.read().then(function (step) {
            if (r.dead) return;
            if (step.done) { nativeFail(r, '原生视频流已结束'); return; }
            r.buffer = r.buffer.length ? rawConcat([r.buffer, step.value]) : step.value;
            while (!r.dead && r.buffer.length >= 13) {
              const dv = new DataView(r.buffer.buffer, r.buffer.byteOffset, r.buffer.byteLength);
              const length = dv.getUint32(0), flags = dv.getUint8(4), ts = Number(dv.getBigUint64(5));
              if (!length || length > 16 * 1024 * 1024) { nativeFail(r, '原生视频帧格式异常'); return; }
              if (r.buffer.length < 13 + length) break;
              const data = r.buffer.slice(13, 13 + length); r.buffer = r.buffer.slice(13 + length);
              try {
                r.decoder.decode(new EncodedVideoChunk({ type: (flags & 1) ? 'key' : 'delta', timestamp: ts, data: data }));
              } catch (e) { nativeFail(r, (e && e.message) || '解码提交失败'); return; }
            }
            if (!r.dead) return pull();
          });
        }
        return pull();
      }).catch(function (e) { if (r.dead || (e && e.name === 'AbortError')) return; nativeFail(r, (e && e.message) || '原生流请求失败'); });
    } catch (e) { nativeFail(r, (e && e.message) || '本机视频解码初始化失败'); }
  }
  function startOriginal(p, key) {
    var video = $('#cameraOriginal'); if (!video) { S.decodeMode = 'mjpeg'; return; }
    const mediaInfo = (S.data && S.data.app && S.data.app.media) || {};
    if (!p.demo && !mediaInfo.ffmpeg) { startNative(p, key); return; }
    stopOriginal();
    var r = { key: key, serial: p.serial, abort: new AbortController(), ms: null, url: '', sb: null, busy: false, dead: false, status: 'connecting', error: '', width: 0, height: 0, queue: [], buffer: new Uint8Array(0), initParts: [], segmentParts: [], hasInit: false, initQueued: false, reader: null, codec: '' };
    S.rawCam = r;
    try {
      r.ms = new MediaSource(); r.url = URL.createObjectURL(r.ms); video.src = r.url;
      r.opened = new Promise(function (resolve, reject) { r.ms.addEventListener('sourceopen', function () { resolve(); }, { once: true }); r.ms.addEventListener('error', function () { reject(new Error('MediaSource 无法打开')); }, { once: true }); });
    } catch (e) { rawFail(r, '无法创建媒体播放器'); return; }
    fetch('/api/camera/original?serial=' + encodeURIComponent(p.serial) + '&t=' + Date.now(), { cache: 'no-store', signal: r.abort.signal }).then(function (res) {
      if (!res.ok) { return res.json().catch(function () { return {}; }).then(function (d) { throw new Error(d.error || ('HTTP ' + res.status)); }); }
      if (!res.body || !res.body.getReader) throw new Error('浏览器不支持流式读取');
      r.reader = res.body.getReader();
      function pull() {
        return r.reader.read().then(function (step) {
          if (r.dead) return;
          if (step.done) { rawFail(r, '原始视频流已结束'); return; }
          r.buffer = r.buffer.length ? rawConcat([r.buffer, step.value]) : step.value;
          rawConsume(r);
          if (!r.dead) return pull();
        });
      }
      return pull();
    }).catch(function (e) { if (r.dead || (e && e.name === 'AbortError')) return; rawFail(r, (e && e.message) || '拉流失败'); });
  }
  function renderCamera(p) {
    const enabled = features().camera;
    const cam = p.camera || {};
    const status = p.status || {}; const cameras = status.cameras || {}; const camOptions = Array.isArray(cameras.options) ? cameras.options : [];
    const pendingCam = S.cameraSwitchPending;
    if (pendingCam && cameras.current === pendingCam.target) {
      S.cameraSwitchPending = null; toast('已确认切换到' + pendingCam.label, 'success');
    } else if (pendingCam && Date.now() > pendingCam.until) {
      S.cameraSwitchPending = null; toast('未收到打印机摄像头切换确认，请检查实况是否被 Studio / Handy 占用', 'error');
    }
    const stage = $('#cameraStage'), img = $('#cameraImage'), video = $('#cameraOriginal'), canvasNative = $('#cameraNative');
    const mediaInfo = (S.data && S.data.app && S.data.app.media) || {};
    if (!p.demo && !mediaInfo.ffmpeg) S.decodeMode = 'original';
    else if (S.decodeMode === 'original' && !p.demo && !rawMseAvailable()) S.decodeMode = 'mjpeg';
    const originalPreferred = !!(enabled && !p.demo && S.decodeMode === 'original');
    const liveBusy = !!(p.live && (p.live.enabled || p.live.state === 'starting' || p.live.state === 'live'));
    // Nothing pulls RTSP/MJPEG until the user presses Play. Camera switches preserve playback intent.
    const playbackWanted = !!(enabled && S.cameraPlayRequested && p.connected && p.service_state !== 'stopped');
    const canOriginal = playbackWanted && originalPreferred && S.view === 'overview' && !S.cameraSwitchPending && !S.actionBusy.camera_switch && !liveBusy;
    const useOriginal = canOriginal;
    // In original mode MJPEG is only a fallback for active HLS on the overview; never run it hidden on another view.
    const useCompatible = !!(playbackWanted && !useOriginal && !S.cameraSwitchPending && !S.actionBusy.camera_switch && (!originalPreferred || (S.view === 'overview' && liveBusy)));
    var raw = null; let rawKey = '';
    if (useOriginal) {
      if (S.cameraAttached) clearMjpeg();
      rawKey = p.serial + '|' + (cameras.current == null ? '' : cameras.current) + '|' + (status.rtsp_url || '');
      const blocked = S.nativeFailKey === rawKey && Date.now() < S.nativeFailUntil;
      if (!blocked && (!S.rawCam || S.rawCam.key !== rawKey || S.rawCam.dead)) startOriginal(p, rawKey);
      raw = S.rawCam;
    } else if (S.rawCam) { stopOriginal(); }
    if (useCompatible) {
      const camReady = cam.state === 'streaming' || cam.state === 'idle' || cam.state === 'connecting' || (cam.state === 'error' && S.cameraAttached === p.serial && Date.now() < S.cameraRetryUntil);
      if (camReady) {
        if (S.cameraAttached !== p.serial) { S.cameraAttached = p.serial; img.src = p.urls.stream + '&t=' + Date.now(); }
      } else if (S.cameraAttached) { clearMjpeg(); }
    } else if (S.cameraAttached) { clearMjpeg(); }

    let mode = 'idle', pill = '待机', title = '相机按需待机', msg = cam.message || '正在准备实时画面…', retry = false;
    if (!enabled) { mode = 'off'; pill = '已关闭'; title = '实时画面已关闭'; msg = '可在「设置 → 实时相机画面」中重新启用。'; }
    else if (!S.cameraPlayRequested) { mode = 'paused'; pill = S.cameraPosterReady ? '已暂停' : '待播放'; title = ''; msg = ''; }
    else if (useOriginal) {
      if (raw && !raw.native && raw.status !== 'playing' && video && video.readyState >= 2 && video.videoWidth > 0) { raw.status = 'playing'; raw.width = video.videoWidth; raw.height = video.videoHeight; }
      if (raw && raw.status === 'playing') { mode = 'live'; pill = 'LIVE'; title = ''; msg = ''; }
      else if (!raw && S.nativeFailKey === rawKey && Date.now() < S.nativeFailUntil) { mode = 'error'; pill = '解码异常'; title = '原始画面接收失败'; msg = '5 秒后自动重试，也可点击重新连接'; retry = true; }
      else { mode = 'connecting'; pill = raw && raw.native ? '本机解码中' : (rawMseAvailable() ? '原画连接中' : '正在连接'); title = '正在连接打印机原始码流…'; msg = raw && raw.native ? 'Python 原生 RTSPS 直通 · 浏览器 WebCodecs 本机解码' : 'H.264 原码直通 · 由当前浏览器/GPU 解码'; }
    }
    else if (useCompatible && cam.state === 'streaming') { mode = 'live'; pill = p.demo ? 'DEMO · LIVE' : 'LIVE'; }
    else if (useCompatible && cam.state === 'error') {
      if (S.cameraAttached === p.serial && Date.now() < S.cameraRetryUntil) { mode = 'connecting'; pill = '重连中'; title = '正在重新连接相机…'; msg = cam.message || '等待恢复局域网画面'; }
      else { mode = 'error'; pill = '信号异常'; title = '相机暂时不可用'; msg = cam.message || '请检查局域网模式实况'; retry = true; }
    } else if (useCompatible && cam.state === 'connecting') { mode = 'connecting'; pill = S.cameraSwitchPending ? '切换中' : '正在连接'; title = S.cameraSwitchPending ? ('正在切换到' + S.cameraSwitchPending.label + '…') : '正在唤醒相机…'; msg = cam.message || '连接 RTSPS 加密视频流'; }
    else if (playbackWanted && originalPreferred) { mode = 'connecting'; pill = '等待相机'; title = '正在准备原始直通画面…'; msg = '相机就绪后由本机解码播放'; }
    else { mode = 'idle'; pill = '待机'; title = '相机暂时不可用'; msg = cam.message || '等待相机就绪'; retry = false; }

    const awaiting = !S.cameraPlayRequested;
    stage.dataset.state = mode;
    stage.classList.toggle('raw-mode', !!useOriginal);
    stage.classList.toggle('awaiting-play', !!(enabled && awaiting));
    stage.classList.toggle('has-poster', !!(enabled && awaiting && S.cameraPosterReady));
    if (video) {
      const videoActive = !!(useOriginal && mode === 'live' && !(raw && raw.native));
      video.classList.toggle('is-active', videoActive);
      if (videoActive && video.paused) video.play().catch(function () {});
    }
    if (canvasNative) canvasNative.classList.toggle('is-active', !!(useOriginal && mode === 'live' && raw && raw.native));
    setText('livePillText', pill);
    setText('cameraFallbackTitle', title); setText('cameraFallbackMsg', msg);
    show($('#btnCamRetry'), retry);

    const playBtn = $('#btnCameraPlay');
    if (playBtn) {
      const activePlayback = !!S.cameraPlayRequested;
      playBtn.classList.toggle('is-mini', activePlayback);
      playBtn.classList.toggle('is-original', !!(originalPreferred && (useOriginal || awaiting)));
      playBtn.disabled = !enabled;
      const tip = activePlayback ? '暂停播放并停止拉流' : '播放实时画面';
      playBtn.title = tip; playBtn.setAttribute('aria-label', tip); playBtn.setAttribute('aria-pressed', activePlayback ? 'true' : 'false');
    }
    const heroEyebrow = $('#heroEyebrow');
    if (heroEyebrow) {
      let eye = '正在观看';
      if (!enabled) eye = '实时画面已关闭';
      else if (awaiting) eye = S.cameraPosterReady ? '已暂停 · 点击播放继续' : (originalPreferred ? '点击播放 · 原始画面' : (p.demo ? '点击播放 · 实时画面' : '点击播放 · 兼容画面'));
      else if (mode === 'connecting') eye = '正在连接相机';
      else if (mode === 'error') eye = '相机暂时不可用';
      setText('heroEyebrow', eye);
    }

    const rawEngine = !!(useOriginal || (originalPreferred && awaiting));
    const engineBtn = $('#btnCameraEngine');
    if (engineBtn) {
      const rawLive = !!(useOriginal && raw && raw.status === 'playing');
      const dims = raw && raw.width ? (raw.width + '×' + raw.height) : '';
      engineBtn.classList.toggle('is-original', rawEngine);
      engineBtn.disabled = false;
      const noFfmpeg = !p.demo && !mediaInfo.ffmpeg;
      engineBtn.textContent = noFfmpeg ? '原画直通 · Rust 解码' : (rawEngine ? (rawLive && dims ? ('原画 ' + dims + ' · 客户端解码') : '原画直通 · 客户端解码') : (p.demo ? '演示合成 · MJPEG' : '兼容模式 · NAS转码'));
      engineBtn.title = noFfmpeg ? 'Windows 精简版：Rust 原生 RTSPS 解包 + 浏览器 WebCodecs 本机解码，无 FFmpeg、无 NAS 转码' : (p.demo ? '离线演示只有合成 MJPEG；连接真实 H3C 后可选原始 H.264 直通并在客户端解码' : (rawEngine ? '当前是原始 H.264 直通：不在 NAS 解码、不缩放、不转码；由当前浏览器的媒体解码器处理，GPU 可用时硬件加速。点击切换兼容 MJPEG' : '当前是兼容 MJPEG：由 NAS 解码缩放后逐帧传输。点击切换原始输出（客户端解码，GPU 可用时硬解）'));
    }
    const hud = $('#cameraHud');
    if (hud) {
      const hudOn = !!(enabled && (mode === 'live' || (awaiting && S.cameraPosterReady && p.connected)));
      hud.hidden = !hudOn;
      const s = status;
      const prog = clamp(Math.round(Number(s.progress) || 0), 0, 100);
      const fmt = function (v) { const n = Number(v); return v == null || !Number.isFinite(n) ? '—' : String(Math.round(n)); };
      setText('heroHudProgress', prog + '%'); $('#heroHudRing').style.setProperty('--p', String(prog));
      setText('heroHudNozzle', fmt(s.nozzle && s.nozzle.now)); setText('heroHudBed', fmt(s.bed && s.bed.now));
    }
    const switcher = $('#cameraSwitch');
    if (switcher) {
      const showSwitch = enabled && p.service_state !== 'stopped' && camOptions.length > 0 && !!cameras.switchable;
      switcher.hidden = !showSwitch;
      if (showSwitch) {
        const canSwitch = !!features().control && !!p.connected && !!(status.capabilities && status.capabilities.liveview_switch);
        const sig = camOptions.map(function (c) { return [c.id, c.key, c.label, c.active].join(':'); }).join('|') + '#' + (canSwitch ? '1' : '0') + '#' + (S.cameraSwitchPending ? S.cameraSwitchPending.target : '') + '#' + (S.actionBusy.camera_switch ? '1' : '0');
        if (switcher.dataset.sig !== sig) {
          switcher.dataset.sig = sig;
          switcher.innerHTML = camOptions.map(function (c) {
            const pending = S.cameraSwitchPending && S.cameraSwitchPending.target === c.id;
            const busy = !!S.actionBusy.camera_switch;
            const cls = 'camera-choice' + (c.active && !S.cameraSwitchPending ? ' is-active' : '') + (pending ? ' is-pending' : '');
            const disabled = !canSwitch || !!S.cameraSwitchPending || busy;
            const tip = !features().control ? '控制功能已在设置中停用' : !p.connected ? '打印机未连接' : c.active ? '当前实况摄像头' : '切换到' + c.label + '（同一时间只输出一路，其他查看端会跟随）';
            return '<button type="button" class="' + cls + '" data-camera-key="' + esc(c.key) + '" data-camera-id="' + esc(c.id) + '" data-camera-label="' + esc(c.label) + '" aria-pressed="' + (c.active ? 'true' : 'false') + '"' + (disabled ? ' disabled' : '') + ' title="' + esc(tip) + '"><i></i><span>' + esc(c.label) + '</span></button>';
          }).join('');
        }
      } else if (switcher.innerHTML) { switcher.innerHTML = ''; }
    }
    const s = status;
    let hero = s.task || '';
    if (!hero) {
      if (s.state === 'IDLE') hero = '打印舱空闲 · 实时画面待命';
      else if (s.state === 'FINISHED') hero = '打印已完成 · 等待取下成品';
      else if (s.state === 'FAILED') hero = '打印任务异常';
      else hero = '等待打印机上报任务…';
    }
    setText('heroTask', hero);
    setText('heroLayer', s.layers > 0 ? ('层 ' + s.layer + ' / ' + s.layers) : (s.state === 'IDLE' ? 'STANDBY' : '—'));
    setText('heroPlate', s.layers > 0 || s.plate ? 'PLATE ' + pad2(Number(s.plate || s.plate_id || 1)) : (p.model || 'BAMBU') + ' · LAN');
  }
  $('#btnCameraPlay').addEventListener('click', function () {
    const p = getPrinter(); if (!p) return;
    if (!features().camera) { toast('实时相机画面已在设置中停用', 'info'); return; }
    if (S.cameraPlayRequested) {
      const kept = captureCameraPoster();
      S.cameraPlayRequested = false;
      clearCamera(); renderAll();
      toast(kept ? '已暂停播放，保留最后一帧画面；相机拉流已停止' : '已暂停播放，相机拉流已停止', 'info');
    } else {
      if (!p.connected) { toast('打印机尚未连接，暂时无法播放实时画面', 'error'); return; }
      clearCameraPoster(); S.cameraPlayRequested = true; S.rawFailures = 0; S.nativeFailKey = ''; S.nativeFailUntil = 0;
      renderAll();
      const mediaInfo = (S.data && S.data.app && S.data.app.media) || {};
      toast((!p.demo && !mediaInfo.ffmpeg) || (S.decodeMode === 'original' && !p.demo) ? '开始播放原始直通 · Rust 原生 RTSPS + 浏览器/GPU 解码' : '开始播放兼容画面 · NAS MJPEG转码', 'info');
    }
  });
  $('#btnCamSnap').addEventListener('click', function () {
    const p = getPrinter(); if (!p) return;
    let canvas = null;
    try {
      const frame = currentCameraFrame();
      if (frame) {
        canvas = document.createElement('canvas'); canvas.width = frame.w; canvas.height = frame.h;
        canvas.getContext('2d').drawImage(frame.source, 0, 0, frame.w, frame.h);
      } else if (S.cameraPosterReady) {
        canvas = $('#cameraPoster');
      }
    } catch (e) { canvas = null; }
    if (!canvas || !canvas.width) { toast('还没有可保存的画面，请先播放实时视频', 'info'); return; }
    const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
    const filename = 'bambu-' + (p.demo ? 'demo' : 'camera') + '-' + stamp + '.png';
    canvas.toBlob(function (blob) {
      if (!blob) { toast('当前浏览器无法导出截图', 'error'); return; }
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a'); a.href = url; a.download = filename;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 5000);
      toast('已保存当前画面截图（PNG）', 'success');
    }, 'image/png');
  });
  $('#btnCameraEngine').addEventListener('click', function () {
    const p = getPrinter(); if (!p) return;
    const mediaInfo = (S.data && S.data.app && S.data.app.media) || {};
    if (!p.demo && !mediaInfo.ffmpeg) { toast('Windows 精简版：Rust 原生 RTSPS + 浏览器 WebCodecs 解码，无 FFmpeg / NAS 转码，无需切换', 'info'); return; }
    if (S.decodeMode === 'original') {
      S.decodeMode = 'mjpeg'; localStorage.setItem('bambu-deck.camera.decode', 'mjpeg');
      toast('已切换到兼容模式：NAS 转码 MJPEG', 'info');
    } else {
      if (p.demo) { toast('离线演示只有合成 MJPEG；真实 H3C 可使用原始直通', 'info'); return; }
      if (!rawMseAvailable()) { toast('当前浏览器不支持 MediaSource，无法直通原始 H.264', 'error'); return; }
      S.decodeMode = 'original'; S.rawFailures = 0; localStorage.setItem('bambu-deck.camera.decode', 'original');
      toast('已切换到原始输出：H.264 直通 · 不缩放不转码，由当前浏览器/GPU 解码', 'success');
    }
    clearCamera(); renderAll();
  });
  $('#btnFullCam').addEventListener('click', function () {
    const stage = $('#cameraStage');
    if (document.fullscreenElement) document.exitFullscreen().catch(function () {});
    else if (stage.requestFullscreen) stage.requestFullscreen().catch(function () { toast('当前浏览器不允许全屏', 'error'); });
    else toast('当前浏览器不支持全屏观看', 'error');
  });
  $('#btnCamRetry').addEventListener('click', function () {
    const p = getPrinter(); if (!p) return;
    if (S.decodeMode === 'original' && !p.demo) {
      S.nativeFailKey = ''; S.nativeFailUntil = 0;
      stopOriginal(); renderAll(); toast('正在重新请求打印机原始 H.264 码流…', 'info'); return;
    }
    const img = $('#cameraImage');
    S.cameraRetryUntil = Date.now() + 26000; S.cameraAttached = p.serial;
    img.src = p.urls.stream + '&retry=' + Date.now();
    $('#cameraStage').dataset.state = 'connecting';
    toast('正在重新拉取相机画面…', 'info');
  });

  $('#cameraSwitch').addEventListener('click', function (ev) {
    const b = ev.target.closest('button[data-camera-key]'); if (!b || b.disabled) return;
    const p = getPrinter(); if (!p || S.actionBusy.camera_switch || S.cameraSwitchPending) return;
    const target = Number(b.dataset.cameraId), key = b.dataset.cameraKey, label = b.dataset.cameraLabel || '摄像头';
    if (!Number.isFinite(target) || !key) return;
    S.cameraSwitchPending = { target: target, label: label, until: Date.now() + 8700 };
    stopOriginal();
    runAction('camera_switch', async function (pr) {
      try { await sendControl(pr, 'camera_switch', { camera: key }); }
      catch (e) { S.cameraSwitchPending = null; throw e; }
    });
  });

  /* ───────── overview ───────── */
  function setDisabled(id, disabled) { const el = document.getElementById(id); if (el) el.disabled = !!disabled; }

  function renderOverview(p) {
    const s = p.status || {};
    const info = stateUI(s, p);
    const controlOn = features().control && p.connected;
    if (S.view === 'overview') {
      setText('pageEyebrow', '设备');
      setText('pageTitle', p.name || p.model || '打印机');
      setText('pageSub', (p.model || p.machine || 'Bambu') + ' · ' + (p.ip || 'LAN') + ' · ' + (p.connected ? '局域网可达' : (p.message || '离线')));
    }
    const jobCard = $('#jobCard'); jobCard.dataset.state = info[0];
    const badge = $('#stateBadge'); badge.dataset.state = info[0]; setText('stateBadgeText', info[1]);
    const progress = clamp(Number(s.progress) || 0, 0, 100);
    setText('progressValue', s.has_data ? Math.round(progress) : '—');
    $('#progressCircle').style.strokeDashoffset = String(CIRC * (1 - progress / 100));
    setText('progressCaption', s.state === 'IDLE' ? '待机' : s.state === 'FAILED' ? '已中断' : '已完成');

    let task = '';
    if (!s.has_data) task = '正在读取任务…';
    else if (s.task) task = s.task;
    else if (s.state === 'IDLE') task = '打印机空闲';
    else if (s.state === 'FINISHED') task = '打印已完成';
    else if (s.state === 'FAILED') task = '任务异常终止';
    else task = '等待任务信息';
    setText('jobTask', task);
    let sub = '';
    if (s.task) {
      const base = String(s.gcode_file || '').split('/').pop();
      sub = (base ? base : '打印文件') + ' · Plate ' + (s.plate || 1) + (s.layer ? ' · 第 ' + s.layer + ' 层' : '');
    } else if (!p.connected) sub = p.message || '正在重连局域网打印机';
    else if (s.state === 'IDLE') sub = '等待新任务 · 可前往控制中心预热或调风';
    else if (s.state === 'FINISHED') sub = '任务正常结束 · 舱内仍可继续监控';
    else if (s.state === 'FAILED') sub = '请查看告警信息并检查打印舱';
    else sub = p.model ? (p.machine || p.model) + ' · 局域网实时遥测' : '等待打印机上报';
    setText('jobSub', sub);

    const activeJob = ['RUNNING', 'PAUSED', 'PREPARE', 'PAUSING'].indexOf(s.state) >= 0;
    setText('remainTime', activeJob && s.remaining_minutes != null ? fmtDuration(s.remaining_minutes) : '—');
    setText('etaTime', s.state === 'RUNNING' && s.remaining_minutes > 0 ? etaText(s.remaining_minutes) : '—');
    setText('layerCount', s.layers > 0 ? s.layer + ' / ' + s.layers : '—');
    setText('speedName', s.speed_level >= 1 && s.speed_level <= 4 ? SPEED_NAMES[s.speed_level] : '—');
    setText('jobWifi', s.wifi != null ? s.wifi + ' dBm' : (p.connected ? '已连接' : '—'));

    setDisabled('quickPause', !(controlOn && ['RUNNING', 'PREPARE'].indexOf(s.state) >= 0) || !!S.actionBusy.pause);
    setDisabled('quickResume', !(controlOn && s.state === 'PAUSED') || !!S.actionBusy.resume);
    setDisabled('quickStop', !(controlOn && ['RUNNING', 'PAUSED', 'PREPARE'].indexOf(s.state) >= 0) || !!S.actionBusy.stop);
    ['quickPause', 'quickResume', 'quickStop'].forEach(function (id) { const b = document.getElementById(id); if (b) b.title = features().control ? '需连接打印机且处于允许的打印状态' : '控制功能已在设置中停用'; });
    // Single-button chamber-light toggle directly on home (same native LED command as Control Center).
    const homeLight = $('#homeLightBtn'), homeLamp = s.lights && s.lights.chamber, homeLit = !!(homeLamp && homeLamp.lit);
    if (homeLight) {
      homeLight.disabled = !(controlOn && homeLamp && homeLamp.controllable) || !!S.actionBusy.light;
      homeLight.classList.toggle('is-lit', homeLit); homeLight.classList.toggle('is-busy', !!S.actionBusy.light);
      homeLight.setAttribute('aria-pressed', homeLit ? 'true' : 'false');
      homeLight.title = !features().control ? '控制已在设置中停用' : !p.connected ? '打印机未连接' : !homeLamp ? '打印机未上报舱内照明' : homeLit ? '舱内灯已点亮 · 点击关闭' : '舱内灯已关闭 · 点击开启';
      const lt = $('#homeLightText'); if (lt) lt.textContent = !homeLamp ? '—' : S.actionBusy.light ? '…' : homeLit ? '开' : '关';
    }

    // temperatures
    const limits = s.limits || { nozzle_max: 350, bed_max: 120, chamber_max: 65 };
    const has = !!s.has_data;
    const tempSet = [
      { key: 'nozzle', now: s.nozzle && s.nozzle.now, target: s.nozzle && s.nozzle.target, max: limits.nozzle_max || 350, nowId: 'ovNozzleNow', tarId: 'ovNozzleTarget', barId: 'ovNozzleBar', tile: 'ovTempNozzle', emId: 'ovNozzleState' },
      { key: 'bed', now: s.bed && s.bed.now, target: s.bed && s.bed.target, max: limits.bed_max || 120, nowId: 'ovBedNow', tarId: 'ovBedTarget', barId: 'ovBedBar', tile: 'ovTempBed', emId: 'ovBedState' },
      { key: 'chamber', now: s.chamber ? s.chamber.now : null, target: s.chamber ? s.chamber.target : null, max: limits.chamber_max || 65, nowId: 'ovChamberNow', tarId: 'ovChamberTarget', barId: 'ovChamberBar', tile: 'ovTempChamber', emId: 'ovChamberState' }
    ];
    tempSet.forEach(function (t) {
      const tile = document.getElementById(t.tile); if (!tile) return;
      const visible = t.key !== 'chamber' || !!s.chamber;
      tile.classList.toggle('hidden', !visible);
      if (!visible) return;
      setText(t.nowId, has && t.now != null ? fmtTemp(t.now) : '—');
      setText(t.tarId, t.target != null ? fmtTemp(t.target) : '—');
      const pct = clamp((Number(t.now) || 0) / t.max * 100, 0, 100);
      const bar = document.getElementById(t.barId); if (bar) bar.style.width = pct.toFixed(1) + '%';
      const heating = has && t.target != null && t.target > 0.5 && Number(t.now) < t.target - 0.8;
      tile.classList.toggle('is-heating', heating);
      setText(t.emId, heating ? '升温中' : (t.target > 0.5 ? '恒温' : '实时'));
    });

    // airflow summary
    const fans = s.fans || {};
    const fanKeys = Object.keys(fans).filter(function (k) { return k !== 'heatbreak'; });
    const fanSig = p.serial + '|' + fanKeys.map(function (k) { return [k, fans[k].label, fans[k].controllable].join(':'); }).join(',');
    const modeLabel = (s.fan_mode && s.fan_mode.label) || (s.native_fans ? '固件气流模式' : 'PWM 反馈');
    setText('ovFanMode', modeLabel);
    if (fanSig !== S.fanSig) {
      S.fanSig = fanSig;
      const box = $('#fanSummary'); box.textContent = '';
      if (!fanKeys.length) { box.innerHTML = '<div class="materials-empty">' + icon('fan') + '未收到风扇转速上报</div>'; }
      fanKeys.forEach(function (key) {
        const f = fans[key];
        const item = document.createElement('div'); item.className = 'fan-sum-item' + (f.controllable ? '' : ' is-auto'); item.dataset.fan = key;
        item.innerHTML = '<span class="fan-sum-icon">' + icon('fan', 'fan-propeller') + '</span><div class="fan-sum-main"><div class="fan-sum-label"><span>' + esc(f.label) + '</span><em>' + (f.controllable ? '可调' : '自动') + '</em></div><div class="fan-sum-bar"><i></i></div></div><b class="fan-sum-value">0%</b>';
        box.appendChild(item);
      });
    }
    fanKeys.forEach(function (key) {
      const item = $('#fanSummary .fan-sum-item[data-fan="' + key + '"]'); if (!item) return;
      const pct = clamp(Math.round(Number(fans[key].percent) || 0), 0, 100);
      const val = $('.fan-sum-value', item); if (val) val.textContent = pct + '%';
      const bar = $('.fan-sum-bar i', item); if (bar) bar.style.width = pct + '%';
      const prop = $('.fan-propeller', item);
      if (prop) { prop.classList.toggle('is-spinning', pct > 0); prop.style.setProperty('--dur', (3.2 - pct * 0.022).toFixed(2) + 's'); }
    });

    renderMaterials(p);

    // alerts
    const alertBox = $('#overviewAlert'); const alertMsgs = [];
    let danger = false;
    if (!p.connected && ['connecting', 'config_error'].indexOf(p.service_state) < 0) { alertMsgs.push(p.message || '与打印机的连接已中断'); danger = true; }
    if (s.hms_total > 0) { const h = (s.hms || [])[0]; alertMsgs.push('打印机上报 ' + s.hms_total + ' 条 HMS 提示' + (h ? '（首条 attr ' + h.attr + ' / code ' + h.code + '）' : '')); danger = true; }
    if (s.print_error) { alertMsgs.push('打印错误码 ' + s.print_error + '，请检查打印舱'); danger = true; }
    if (alertMsgs.length) { setText('overviewAlertText', alertMsgs.join('；')); alertBox.classList.remove('hidden'); alertBox.classList.toggle('is-danger', danger); } else alertBox.classList.add('hidden');
  }

  function renderMaterials(p) {
    const s = p.status || {}; const ams = s.ams || { units: [], external_spool: null, active: null };
    const sig = p.serial + '|' + JSON.stringify(ams);
    const box = $('#materialsBody'); if (!box) return;
    if (sig !== S.materialSig) {
      S.materialSig = sig;
      const unit = (ams.units || [])[0];
      if (!unit) {
        S.materialSlot = null; setText('ovAmsName', '未检测');
        box.innerHTML = '<div class="materials-empty">' + icon('layers') + '未检测到 AMS 耗材单元<br>状态将随打印机上报自动出现</div>';
        return;
      }
      setText('ovAmsName', unit.name + (ams.units.length > 1 ? ' +' + (ams.units.length - 1) : ''));
      const present = unit.slots.filter(function (x) { return x.present; });
      if (S.materialSlot == null || !present.some(function (x) { return x.slot === S.materialSlot; })) {
        S.materialSlot = ams.active && ams.active.unit === unit.unit ? ams.active.slot : (present.length ? present[0].slot : null);
      }
      let html = '<div class="spool-ribbon" style="--slot-count:' + unit.slots.length + '">';
      unit.slots.forEach(function (slot) {
        const cls = 'spool' + (slot.present ? '' : ' is-empty') + (slot.active ? ' is-active' : '') + (slot.slot === S.materialSlot ? ' is-selected' : '');
        const style = slot.present ? ' style="--fil:#' + esc(slot.color || '444444') + '"' : '';
        html += '<button type="button" class="' + cls + '" data-slot="' + slot.slot + '"' + (slot.present ? '' : ' disabled') + ' title="' + esc('槽位 ' + slot.number + (slot.present ? ' · ' + (slot.type || '耗材') : ' · 空')) + '"><span class="spool-orb"' + style + '></span><span class="spool-num">' + pad2(slot.number) + '</span></button>';
      });
      html += '</div><div class="material-detail-slot" id="materialDetail"></div><div class="ams-zones">';
      (unit.zones || []).slice(0, 2).forEach(function (z) {
        html += '<div class="zone-pill"><span>干燥区 ' + (z.index + 1) + ' · ' + (z.temp != null ? z.temp + '°C' : '—') + '</span><b>' + (z.humidity != null ? z.humidity + '%' : '—') + '<em>RH</em></b></div>';
      });
      html += '</div>';
      box.innerHTML = html;
    }
    renderMaterialDetail(p);
  }
  function renderMaterialDetail(p) {
    const s = p.status || {}; const ams = s.ams || {}; const unit = (ams.units || [])[0]; const host = $('#materialDetail'); if (!host || !unit) return;
    $$('#materialsBody .spool').forEach(function (el) { el.classList.toggle('is-selected', Number(el.dataset.slot) === S.materialSlot); });
    const slot = unit.slots.find(function (x) { return x.slot === S.materialSlot; });
    if (!slot) { host.innerHTML = ''; return; }
    const sw = document.createElement('div');
    const color = slot.color || '444444';
    let html = '<div class="material-detail" style="--fil:#' + esc(color) + '"><span class="material-orb"></span><div class="material-info"><strong>' + esc((slot.type || '未识别耗材') + (slot.brand ? ' · ' + slot.brand : '')) + '</strong><small>槽位 ' + pad2(slot.number) + ' · ' + (slot.active ? '正在进料' : '已装载') + ' · #' + esc(color) + '</small></div>';
    if (slot.remain != null) {
      html += '<div class="material-remain"><b>' + fmtInt(slot.remain) + '</b><span>%</span><small>' + (slot.remain_g != null ? '约 ' + fmtInt(slot.remain_g) + ' g' : '已上报余量') + '</small></div>';
    } else if (slot.remain_g != null) {
      html += '<div class="material-remain"><b>' + fmtInt(slot.remain_g) + '</b><span>g</span><small>估算余量</small></div>';
    } else {
      html += '<div class="material-remain is-unknown"><b>余量未标定</b><small>仍可正常打印</small></div>';
    }
    html += '</div>';
    host.innerHTML = html;
  }
  $('#materialsBody').addEventListener('click', function (ev) {
    const sp = ev.target.closest('.spool'); if (!sp || sp.disabled) return;
    S.materialSlot = Number(sp.dataset.slot);
    const p = getPrinter(); if (p) renderMaterialDetail(p);
  });

  /* ───────── job quick actions ───────── */
  async function runAction(key, fn) {
    if (S.actionBusy[key]) return;
    S.actionBusy[key] = true;
    const p = getPrinter(); renderAll();
    try { await fn(p); } catch (e) { toast(e.message || '操作失败', 'error'); } finally { delete S.actionBusy[key]; renderAll(); if (S.online) refreshState(true); }
  }
  async function sendControl(p, action, params) {
    const body = Object.assign({ serial: p.serial, action: action }, params || {});
    const res = await post('/api/control', body);
    if (res.ok) toast((res.summary || '指令已发送') + (res.receipt_status === 'acked' ? ' · 已生效' : ' · 已发送，等待打印机回执'), 'success');
    return res;
  }
  function askStop(p) {
    const s = p.status || {};
    confirmDialog('停止当前打印？', '将结束「' + (s.task || '当前任务') + '」的打印，打印头会回到待机位置。此操作不可恢复，需要重新发起打印；已打印的层数无法续打。', '停止打印').then(function (ok) { if (ok) runAction('stop', async function (pr) { await sendControl(pr, 'stop', {}); }); });
  }
  $('#quickPause').addEventListener('click', function () { runAction('pause', async function (p) { await sendControl(p, 'pause', {}); }); });
  $('#quickResume').addEventListener('click', function () { runAction('resume', async function (p) { await sendControl(p, 'resume', {}); }); });
  $('#quickStop').addEventListener('click', function () { const p = getPrinter(); if (p) askStop(p); });
  $('#homeLightBtn').addEventListener('click', function () {
    const p = getPrinter(); if (!p) return; const lamp = p.status && p.status.lights && p.status.lights.chamber; if (!lamp || !lamp.controllable) return;
    const want = !lamp.lit;
    runAction('light', async function (pr) { await sendControl(pr, 'light', { on: want }); });
  });

  /* ───────── control center ───────── */
  const TEMP_MIN_HEAT = 40;
  function chanState(s, ch) { return ch === 'nozzle' ? s.nozzle : ch === 'bed' ? s.bed : s.chamber; }
  function tempSliderRange(s, ch) {
    const lim = s.limits || { nozzle_max: 350, bed_max: 120, chamber_max: 65, chamber_min_heat: 40 };
    if (ch === 'nozzle') return [0, Number(lim.nozzle_max || 350)];
    if (ch === 'bed') return [0, Number(lim.bed_max || 120)];
    return [0, Math.max(1, Number(lim.chamber_max || 65) - Number(lim.chamber_min_heat || 40) + 1)];
  }
  function sliderToTemp(ch, raw) {
    raw = Math.round(Number(raw));
    return ch === 'chamber' ? (raw <= 0 ? 0 : 39 + raw) : raw;
  }
  function tempToSlider(ch, val) {
    if (ch !== 'chamber') return clamp(Math.round(Number(val) || 0), 0, 350);
    val = Math.round(Number(val) || 0);
    return val <= 0 ? 0 : clamp(val - 39, 1, 26);
  }
  function validateTempValue(s, ch, v) {
    if (v == null || typeof v !== 'number' || !isFinite(v) || Math.floor(v) !== v) return '目标温度必须是整数';
    const lim = s.limits || {};
    if (ch === 'nozzle') { const hi = Number(lim.nozzle_max || 350); return v >= 0 && v <= hi ? '' : '喷嘴目标温度需在 0–' + hi + ' °C'; }
    if (ch === 'bed') { const hi = Number(lim.bed_max || 120); return v >= 0 && v <= hi ? '' : '热床目标温度需在 0–' + hi + ' °C'; }
    const lo = Number(lim.chamber_min_heat || 40), hi = Number(lim.chamber_max || 65);
    if (v === 0 || (v >= lo && v <= hi)) return '';
    return '腔体加热需设为 0 °C（关闭）或 ' + lo + '–' + hi + ' °C';
  }
  function temperatureEnabled(p, caps) { return features().control && p.connected && !!caps.temperature && !!caps.thermal_unlocked; }
  function fanEnabled(p, caps) { return features().control && p.connected && !!caps.fan && !!caps.thermal_unlocked; }
  function styleLock(banner, kind, title, text) {
    banner.classList.remove('is-unlocked', 'is-error');
    if (kind === 'unlocked') banner.classList.add('is-unlocked'); else if (kind === 'error') banner.classList.add('is-error');
    const t = $('strong', banner), m = $('span:not(.lock-ico)', banner);
    if (t) t.textContent = title; if (m) m.textContent = text;
    const ico = $('.lock-ico use', banner); if (ico) ico.setAttribute('href', kind === 'unlocked' ? '#i-check' : kind === 'error' ? '#i-info' : '#i-lock');
  }

  function renderControl(p) {
    if (!p) return;
    const s = p.status || {}; const caps = s.capabilities || {}; const lim = s.limits || {};
    const f = features(); const ctl = !!f.control;
    const controlOn = ctl && p.connected;
    const channels = ['nozzle', 'bed', 'chamber'];

    // Clear drafts already confirmed by telemetry.
    channels.forEach(function (ch) {
      const st = chanState(s, ch);
      if (Object.prototype.hasOwnProperty.call(S.drafts.temp, ch) && st && Number.isFinite(S.drafts.temp[ch]) && Number(st.target) === S.drafts.temp[ch]) delete S.drafts.temp[ch];
    });

    const thermalLock = $('#thermalLock');
    if (!ctl) styleLock(thermalLock, 'error', '控制已在设置中停用', '当前为只读观察模式，温度与风扇不会接受写入。');
    else if (!p.connected) styleLock(thermalLock, 'error', '尚未连接到打印机', p.message || '等待局域网 MQTT 连接恢复。');
    else if (!caps.temperature) styleLock(thermalLock, 'error', '当前机型仅提供温度监测', '原生温控写入目前适用于 H3C / P3C 平台；其它机型保持只读，避免发送未验证指令。');
    else if (!caps.thermal_unlocked) styleLock(thermalLock, 'locked', '打印任务进行中 · 热管理已锁定', '为避免干扰当前工艺，打印、暂停或准备期间不能改温度。任务结束后会自动解锁；任务控制与灯光仍可使用。');
    else styleLock(thermalLock, 'unlocked', '空闲状态 · 可以安全设定目标温度', '打印或准备任务启动后会自动重新锁定，防止误触影响打印质量。');
    const canTemp = temperatureEnabled(p, caps);

    channels.forEach(function (ch) {
      const st = chanState(s, ch) || { now: null, target: null };
      const cfg = {
        nozzle: ['ctrlNozzleNow', 'ctrlNozzleTarget', 'ctrlNozzleRange', 'ctrlNozzleInput', ch],
        bed: ['ctrlBedNow', 'ctrlBedTarget', 'ctrlBedRange', 'ctrlBedInput', ch],
        chamber: ['ctrlChamberNow', 'ctrlChamberTarget', 'ctrlChamberRange', 'ctrlChamberInput', ch]
      }[ch];
      const visible = ch !== 'chamber' || !!s.chamber;
      const wrap = $('.temp-channel[data-channel="' + ch + '"]');
      if (wrap) { wrap.classList.toggle('is-disabled', !canTemp || !visible); wrap.classList.toggle('hidden', !visible); }
      if (!visible) return;
      setText(cfg[0], s.has_data && st.now != null ? fmtTemp(st.now) : '—');
      setText(cfg[1], st.target != null ? fmtTemp(st.target) : '—');
      const range = document.getElementById(cfg[2]), input = document.getElementById(cfg[3]);
      const busy = !!S.actionBusy['temp:' + ch];
      const [lo, hi] = tempSliderRange(s, ch);
      const target = st.target != null ? Math.round(Number(st.target)) : 0;
      const hasDraft = Object.prototype.hasOwnProperty.call(S.drafts.temp, ch);
      const draft = hasDraft ? S.drafts.temp[ch] : target;
      const sliderVal = Number.isFinite(draft) ? clamp(tempToSlider(ch, draft), lo, hi) : tempToSlider(ch, target);
      if (range) {
        range.min = String(lo); range.max = String(hi);
        range.value = String(sliderVal);
        range.disabled = !canTemp;
        range.style.setProperty('--fill', (hi > lo ? (sliderVal - lo) / (hi - lo) * 100 : 0).toFixed(1) + '%');
      }
      if (input) {
        input.max = ch === 'chamber' ? String(lim.chamber_max || 65) : String(hi);
        input.disabled = !canTemp;
        if (document.activeElement !== input) input.value = Number.isFinite(draft) ? String(draft) : '';
      }
      const err = hasDraft ? validateTempValue(s, ch, draft) : '';
      const dirty = hasDraft && Number.isFinite(draft) && draft !== target && !err;
      wrap.classList.toggle('has-error', !!err && canTemp);
      if (input) input.classList.toggle('is-invalid', canTemp && hasDraft && !!err);
      $$('.step-btn[data-channel="' + ch + '"]', wrap).forEach(function (b) { b.disabled = !canTemp; });
      $$('.temp-presets button[data-channel="' + ch + '"]', wrap).forEach(function (b) {
        b.disabled = !canTemp;
        const val = Number(b.dataset.tempPreset);
        if (ch === 'chamber') { const floor = Number(lim.chamber_min_heat || 40); if (val !== 0 && (val < floor || val > Number(lim.chamber_max || 65))) b.classList.add('hidden'); }
        b.classList.toggle('is-current-draft', hasDraft && Number.isFinite(draft) && val === draft);
      });
      const applyBtn = $('[data-temp-apply="' + ch + '"]', wrap);
      if (applyBtn) {
        applyBtn.disabled = !(canTemp && dirty) || busy;
        applyBtn.classList.toggle('is-dirty', canTemp && dirty && !busy);
        applyBtn.classList.toggle('is-busy', busy);
        applyBtn.title = !canTemp ? '仅空闲且已连接时可写入目标温度' : !dirty ? '调整温度后点击设定' : '发送原生温度指令';
      }
    });
    const activeHot = s.active_hotend;
    if (activeHot && s.platform === 'h3c') setText('ctrlNozzleHint', '当前挂载 · ' + activeHot.label + '（' + (activeHot.type || '喷嘴') + '）· set_nozzle_temp');
    const chamberChannel = $('.temp-channel.chamber'); if (chamberChannel) chamberChannel.classList.toggle('hidden', !s.chamber);

    // fans
    const fanLock = $('#fanLock');
    if (!ctl) styleLock(fanLock, 'error', '控制已在设置中停用', '风速仅显示实时转速，不发送写入。');
    else if (!p.connected) styleLock(fanLock, 'error', '尚未连接到打印机', p.message || '等待局域网 MQTT 连接恢复。');
    else if (!caps.fan) styleLock(fanLock, 'error', '当前机型仅提供风扇监测', '原生 set_fan 写入目前适用于 H3C / P3C 平台，其它机型不开放手动风速。');
    else if (!caps.thermal_unlocked) styleLock(fanLock, 'locked', '打印任务进行中 · 手动风速已锁定', '正在冷却与控温，请由固件闭环调节。空闲后解锁。');
    else styleLock(fanLock, 'unlocked', '空闲状态 · 三路风扇可手动调速', '松开滑块立即发送；按 10% 步进，固件回报后生效。');
    const canFan = fanEnabled(p, caps);
    if (!canFan) S.drafts.fan = {};
    renderFanControls(p, canFan);
    renderLight(p, controlOn);
    renderAmsControl(p, controlOn);
    renderJobControl(p, controlOn);
  }

  /* v3.5 · Rich material management grid shown in Control Center. Clicking a slot selects it as the feed/retract target. */
  function renderAmsHub(ams, unit) {
    const slots = $('#mgmtSlots'); if (!slots) return;
    const zones = $('#mgmtZones'); const summary = $('#mgmtSummary');
    if (!unit) {
      slots.innerHTML = '<div class="mh-empty">' + icon('layers') + '<span>未检测到 AMS 3H 供料单元<br><small>连接后会显示九槽耗材、颜色、余量与烘干区读数</small></span></div>';
      if (zones) zones.innerHTML = '';
      setText('mgmtSummary', '未连接'); return;
    }
    const active = ams.active && ams.active.unit === 32 ? unit.slots.find(function (x) { return x.slot === ams.active.slot; }) : null;
    const present = unit.slots.filter(function (x) { return x.present; }).length;
    setText('mgmtSummary', '已装 ' + present + ' / ' + unit.slots.length + ' 槽' + (active ? ' · 当前供料 槽 ' + pad2(active.number) : ' · 当前未供料'));
    if (zones) zones.innerHTML = (unit.zones || []).slice(0, 2).map(function (z) { return '<span class="mh-zone"><small>干燥区 ' + (z.index + 1) + '</small><b>' + (z.temp != null ? esc(z.temp) + '°C' : '—') + '</b><em>' + (z.humidity != null ? esc(z.humidity) + '% RH' : '—') + '</em></span>'; }).join('');
    slots.innerHTML = unit.slots.map(function (slot) {
      const presentSlot = !!slot.present; const rawColor = String(slot.color || '').replace(/^#/, ''); const safe = /^[0-9a-fA-F]{6}$/.test(rawColor) ? '#' + rawColor : '#6d7871';
      const remain = slot.remain != null && isFinite(Number(slot.remain)) ? Math.round(Number(slot.remain)) + '%' : null;
      const grams = slot.remain_g != null && isFinite(Number(slot.remain_g)) ? Math.round(Number(slot.remain_g)) + ' g' : null;
      let meta = '空槽 · 无可供耗材';
      if (presentSlot) {
        if (remain != null) meta = '余量 ' + remain + (grams ? ' · ' + grams : '');
        else if (grams) meta = '估算余量 ' + grams;
        else meta = '余量未标定';
      }
      const noz = presentSlot && slot.nozzle_min != null && slot.nozzle_max != null ? '喷嘴温区 ' + slot.nozzle_min + '–' + slot.nozzle_max + ' °C' : '';
      const tooltip = '槽位 ' + slot.number + ' · ' + (presentSlot ? (slot.type || '耗材') + (slot.brand ? ' · ' + slot.brand : '') + (noz ? ' · ' + noz : '') : '空槽');
      return '<button type="button" class="mgmt-slot' + (presentSlot ? '' : ' is-empty') + (slot.active ? ' is-active' : '') + (slot.slot === S.modernAmsSlot ? ' is-selected' : '') + '" data-mgmt-slot="' + slot.slot + '" style="--mgmt-color:' + safe + '" title="' + esc(tooltip) + '" aria-pressed="' + (slot.slot === S.modernAmsSlot ? 'true' : 'false') + '">' +
        '<span class="mgmt-slot-top"><i class="mgmt-color"></i><b>槽 ' + pad2(slot.number) + '</b>' + (slot.active ? '<em><svg class="ico"><use href="#i-check"></use></svg>供料中</em>' : '<span>' + (presentSlot ? (remain != null ? remain + '%' : '已装载') : '空槽') + '</span>') + '</span>' +
        '<strong>' + esc(presentSlot ? (slot.type || '未知耗材') : '空槽') + '</strong>' +
        '<small>' + esc(meta) + '</small></button>';
    }).join('');
  }

  function renderAmsControl(p, controlOn) {
    const s = p.status || {}; const caps = s.capabilities || {}; const ams = s.ams || { units: [] };
    const unit = (ams.units || []).find(function (u) { return u.unit === 32; }) || null;
    renderAmsHub(ams, unit);
    const lock = $('#amsLock');
    if (!features().control) styleLock(lock, 'error', '控制已在设置中停用', '当前为只读观察模式，AMS 不会接受写入。');
    else if (!p.connected) styleLock(lock, 'error', '尚未连接到打印机', p.message || '等待局域网 MQTT 连接恢复。');
    else if (!unit || !caps.ams_feed) styleLock(lock, 'error', '当前机型未上报 AMS 3H 供料机构', '原生进料 / 退料当前适用于 H3C / P3C 的 AMS 3H（单元 id 32）。');
    else if (!caps.thermal_unlocked) styleLock(lock, 'locked', '打印任务进行中 · 进料 / 退料已锁定', '打印、暂停或准备期间禁止供料动作，避免热端与换刀机构冲突；任务结束后解锁。');
    else styleLock(lock, 'unlocked', '空闲状态 · 可从 AMS 3H 进料或为当前槽位退料', '进料会加热喷嘴并可能自动换刀；请确认打印舱安全。');
    const us = $('#modernAmsUnit'), ss = $('#modernAmsSlot');
    if (!unit) {
      us.innerHTML = '<option>未检测到 AMS 3H</option>'; ss.innerHTML = '<option>—</option>'; us.disabled = true; ss.disabled = true;
      setText('modernAmsStatus', '当前不可用'); $('#modernAmsStatus').className = ''; setDisabled('modernAmsLoad', true); setDisabled('modernAmsUnload', true); return;
    }
    if (us.options.length !== 1 || us.value !== '32') { us.innerHTML = '<option value="32">AMS 3H · 九槽</option>'; us.value = '32'; }
    if (S.modernAmsSlot == null || !unit.slots.some(function (x) { return x.slot === S.modernAmsSlot; })) S.modernAmsSlot = ams.active && ams.active.unit === 32 ? ams.active.slot : ((unit.slots.find(function (x) { return x.present; }) || unit.slots[0] || {}).slot ?? 0);
    const optionText = unit.slots.map(function (x) { return '槽 ' + x.number + ' · ' + (x.present ? (x.type || '耗材') : '空槽') + (x.active ? ' · 供料中' : '') + (x.remain != null ? ' · ' + x.remain + '%' : ''); });
    const sig = optionText.join('|');
    if (ss.dataset.sig !== sig) { ss.innerHTML = ''; unit.slots.forEach(function (x, i) { const o = document.createElement('option'); o.value = String(x.slot); o.textContent = optionText[i]; ss.appendChild(o); }); ss.dataset.sig = sig; }
    ss.value = String(S.modernAmsSlot);
    const selected = unit.slots.find(function (x) { return x.slot === S.modernAmsSlot; });
    const active = ams.active && ams.active.unit === 32 ? unit.slots.find(function (x) { return x.slot === ams.active.slot; }) : null;
    const canBase = controlOn && !!caps.ams_feed && !!caps.thermal_unlocked;
    const canLoad = canBase && selected && selected.present && selected.type && !selected.active;
    const canUnload = canBase && active && selected && selected.slot === active.slot && active.present;
    const busyA = !!S.actionBusy.ams;
    us.disabled = busyA; ss.disabled = busyA;
    setDisabled('modernAmsLoad', !canLoad || busyA); setDisabled('modernAmsUnload', !canUnload || busyA);
    let msg = '', cls = '';
    if (busyA) { msg = '等待打印机回执…'; cls = 'is-busy'; }
    else if (!features().control || !p.connected || !caps.ams_feed) msg = '当前仅只读';
    else if (!caps.thermal_unlocked) msg = '空闲后解锁';
    else if (!selected || !selected.present) msg = '请选择有料槽位';
    else if (!active) { msg = '空闲 · 可进料'; cls = 'is-ready'; }
    else if (selected.active) { msg = '当前供料槽 · 可退料'; cls = 'is-ready'; }
    else { msg = '空闲 · 可切换进料'; cls = 'is-ready'; }
    const st = $('#modernAmsStatus'); st.textContent = msg; st.className = cls;
  }

  async function modernAmsAction(load) {
    const p = getPrinter(); if (!p) return; const st = p.status || {}; const caps = st.capabilities || {}; const ams = st.ams || {}; const unit = (ams.units || []).find(function (u) { return u.unit === 32; }); if (!unit) return;
    const slot = unit.slots.find(function (x) { return x.slot === S.modernAmsSlot; }); if (!slot) return;
    if (!features().control || !p.connected || !caps.ams_feed || !caps.thermal_unlocked) { toast('当前状态不允许 AMS 进料 / 退料', 'error'); return; }
    if (load) {
      if (!slot.present || !slot.type) { toast('目标槽位是空槽或未识别到耗材', 'error'); return; }
      if (slot.active) { toast('该槽位已经在供料中', 'info'); return; }
      const ok = await confirmDialog('开始进料？', '将从 AMS 3H 槽位 ' + slot.number + '（' + slot.type + '）送入对应热端。打印机会加热喷嘴并可能自动换刀；仅可在空闲时执行，请确认打印舱内无残留异物。', '开始进料');
      if (!ok) return;
    } else {
      const active = ams.active && ams.active.unit === 32 ? unit.slots.find(function (x) { return x.slot === ams.active.slot; }) : null;
      if (!active) { toast('当前没有供料中的槽位可退料', 'error'); return; }
      if (slot.slot !== active.slot) { toast('请选择正在供料的槽位 ' + active.number + ' 再退料', 'info'); return; }
      const ok = await confirmDialog('确认退料？', '将对当前供料槽位 ' + active.number + '（' + active.type + '）退料并加热喷嘴。AMS 3H 无回卷机构，结束后可能还需手动抽出余丝。仅可在空闲时执行。', '开始退料');
      if (!ok) return;
    }
    runAction('ams', async function (pr) { await sendControl(pr, load ? 'ams_load' : 'ams_unload', { slot: slot.slot }); });
  }
  $('#mgmtSlots').addEventListener('click', function (ev) { const card = ev.target.closest('[data-mgmt-slot]'); if (!card) return; S.modernAmsSlot = Number(card.dataset.mgmtSlot); const p = getPrinter(); if (p) renderControl(p); });
  $('#modernAmsSlot').addEventListener('change', function () { S.modernAmsSlot = Number(this.value); const p = getPrinter(); if (p) renderControl(p); });
  $('#modernAmsLoad').addEventListener('click', function () { modernAmsAction(true); });
  $('#modernAmsUnload').addEventListener('click', function () { modernAmsAction(false); });

  function syncFanRow(row, value, percent) {
    const range = $('input[type="range"]', row), out = $('output', row);
    if (range) { range.value = String(value); range.style.setProperty('--fill', clamp(value, 0, 100) + '%'); }
    if (out) out.textContent = clamp(value, 0, 100) + '%';
    row.classList.toggle('is-pending', value !== percent);
  }
  function renderFanControls(p, canFan) {
    const s = p.status || {}; const fans = s.fans || {};
    const keys = Object.keys(fans).filter(function (k) { return fans[k].controllable; });
    // Clear drafts confirmed by the printer.
    keys.forEach(function (k) { if (Object.prototype.hasOwnProperty.call(S.drafts.fan, k) && Number(fans[k].percent) === S.drafts.fan[k]) delete S.drafts.fan[k]; });
    Object.keys(S.drafts.fan).forEach(function (k) { if (keys.indexOf(k) < 0) delete S.drafts.fan[k]; });
    const sig = p.serial + '|' + keys.map(function (k) { return k + ':' + fans[k].label; }).join(',');
    const box = $('#fanControls');
    if (sig !== S.fanSig) {
      S.fanSig = sig; box.textContent = '';
      if (!keys.length) box.innerHTML = '<div class="materials-empty">' + icon('fan') + '当前机型没有可手动调节的风扇<br>只读转速见下方</div>';
      keys.forEach(function (key) {
        const fdef = fans[key]; const row = document.createElement('div'); row.className = 'fan-control-row'; row.dataset.fan = key;
        row.innerHTML = '<div class="fan-row-info"><span class="fan-row-glyph">' + icon('fan') + '</span><div><strong>' + esc(fdef.label) + '</strong><small>' + esc(fdef.note || '原生风速控制') + '</small></div></div><div class="fan-row-action"><input type="range" min="0" max="100" step="10" data-fan-range="' + esc(key) + '" aria-label="' + esc(fdef.label) + '风速"><output>0%</output></div>';
        box.appendChild(row);
      });
    }
    box.classList.toggle('is-disabled', !canFan);
    keys.forEach(function (key) {
      const row = $('.fan-control-row[data-fan="' + key + '"]', box); if (!row) return;
      const percent = clamp(Math.round(Number(fans[key].percent) || 0), 0, 100);
      const hasDraft = Object.prototype.hasOwnProperty.call(S.drafts.fan, key);
      const value = hasDraft ? S.drafts.fan[key] : percent;
      const range = $('input', row);
      range.disabled = !canFan;
      syncFanRow(row, value, percent);
    });
    const ro = $('#fanReadonly'); const roKeys = Object.keys(fans).filter(function (k) { return !fans[k].controllable; });
    let roHtml = '';
    roKeys.forEach(function (k) { roHtml += '<span class="readonly-pill">' + icon('fan') + esc(fans[k].label) + ' <b>' + Math.round(Number(fans[k].percent) || 0) + '%</b></span>'; });
    if (ro.getAttribute('data-sig') !== p.serial + roKeys.join(',')) { ro.setAttribute('data-sig', p.serial + roKeys.join(',')); ro.innerHTML = ''; roKeys.forEach(function (k) { const pill = document.createElement('span'); pill.className = 'readonly-pill'; pill.dataset.fan = k; pill.innerHTML = icon('fan') + '<span>' + esc(fans[k].label) + '</span> <b>0%</b>'; ro.appendChild(pill); }); }
    roKeys.forEach(function (k) { const b = $('.readonly-pill[data-fan="' + k + '"] b', ro); if (b) b.textContent = Math.round(Number(fans[k].percent) || 0) + '%'; });
    setText('fanProtocolTag', capsFanTag(s));
  }
  function capsFanTag(s) { return s.capabilities && s.capabilities.fan ? 'set_fan · 原生' : '只读监测'; }

  function renderLight(p, controlOn) {
    const s = p.status || {}; const lamp = s.lights && s.lights.chamber;
    const card = $('#lightingCard'), sw = $('#lightSwitch');
    const on = !!(lamp && lamp.lit); const lit = !!(lamp && lamp.mode !== 'off');
    card.classList.toggle('is-lit', lit);
    if (lamp) {
      sw.setAttribute('aria-checked', on ? 'true' : 'false');
      setText('lightStateLabel', on ? '开' : '关');
      const work = s.lights && s.lights.work;
      const modeText = lamp.mode === 'on' ? '舱内 LED 已点亮' : lamp.mode === 'off' ? '舱内 LED 已关闭' : '模式：' + lamp.mode;
      setText('lightStatusText', modeText + (work ? ' · 状态灯' + ({ flashing: '闪烁中（只读）', on: '常亮（只读）', off: '熄灭（只读）' }[work.mode] || ' ' + work.mode) : ''));
    } else { sw.setAttribute('aria-checked', 'false'); setText('lightStateLabel', '—'); setText('lightStatusText', '打印机未上报舱内照明'); }
    sw.disabled = !(controlOn && lamp && lamp.controllable) || !!S.actionBusy.light;
    card.title = !features().control ? '控制已在设置中停用' : (!p.connected ? '打印机未连接' : '');
  }

  /* v3.5 · Speed control now lives directly on the home Current Print card. The old
     control-center Print Job & Speed block (pause/resume/stop + segmented speed) is removed. */
  function renderJobControl(p, controlOn) {
    const s = p.status || {}; const st = s.state; const busy = S.actionBusy;
    const speedOk = controlOn && ['RUNNING', 'PAUSED'].indexOf(st) >= 0 && !busy.speed;
    $$('#homeSpeedControl button').forEach(function (b) {
      const lvl = Number(b.dataset.speed);
      const active = Number(s.speed_level) === lvl;
      b.disabled = !speedOk;
      b.classList.toggle('is-active', active);
      b.setAttribute('aria-pressed', active ? 'true' : 'false');
      b.title = !features().control ? '控制已在设置中停用' : !p.connected ? '打印机未连接' : ['RUNNING', 'PAUSED'].indexOf(st) < 0 ? '仅打印中或暂停时可调速度' : '切换到' + (SPEED_NAMES[lvl] || '') + '档位';
    });
    const hint = $('#homeSpeedHint');
    if (hint) {
      let text = '打印中可实时切换';
      if (busy.speed) text = '正在发送速度指令…';
      else if (!features().control) text = '控制已在设置中停用';
      else if (!p.connected) text = '打印机未连接';
      else if (['RUNNING', 'PAUSED'].indexOf(st) < 0) text = st === 'IDLE' ? '开始打印后可调速' : st === 'FINISHED' ? '任务已完成' : st === 'FAILED' ? '任务异常' : '当前状态不可调速';
      hint.textContent = text;
    }
  }

  // temperature authoring events
  function updateTempDraft(ch, value) {
    S.drafts.temp[ch] = value;
    const p = getPrinter(); if (p) renderControl(p);
  }
  $$('.temp-channel').forEach(function (wrap) {
    const ch = wrap.dataset.channel;
    const range = $('input[type="range"]', wrap), input = $('input[type="number"]', wrap);
    range.addEventListener('input', function () { updateTempDraft(ch, sliderToTemp(ch, Number(range.value))); });
    input.addEventListener('input', function () {
      const raw = input.value.trim();
      S.drafts.temp[ch] = raw === '' ? NaN : Number(raw);
      const p = getPrinter(); if (p) renderControl(p);
    });
    input.addEventListener('blur', function () {
      const p = getPrinter(); if (!p) return;
      if (Object.prototype.hasOwnProperty.call(S.drafts.temp, ch) && !Number.isFinite(S.drafts.temp[ch])) { delete S.drafts.temp[ch]; renderControl(p); }
    });
    input.addEventListener('keydown', function (ev) { if (ev.key === 'Enter') { ev.preventDefault(); const btn = $('[data-temp-apply="' + ch + '"]', wrap); if (btn && !btn.disabled) commitTemp(ch); } });
  });
  $('#controlContent').addEventListener('click', function (ev) {
    const stepBtn = ev.target.closest('[data-temp-step]');
    if (stepBtn) {
      const ch = stepBtn.dataset.channel; const p = getPrinter(); if (!p) return;
      const s = p.status || {}; const st = chanState(s, ch) || {}; const target = Math.round(Number(st.target) || 0);
      const draft = Object.prototype.hasOwnProperty.call(S.drafts.temp, ch) && Number.isFinite(S.drafts.temp[ch]) ? S.drafts.temp[ch] : target;
      const delta = Number(stepBtn.dataset.tempStep);
      let next;
      if (ch === 'chamber') {
        const [lo, hi] = tempSliderRange(s, ch);
        next = sliderToTemp(ch, clamp(tempToSlider(ch, draft) + delta, lo, hi));
      } else { const [lo, hi] = tempSliderRange(s, ch); next = clamp(draft + delta, lo, hi); }
      updateTempDraft(ch, next); return;
    }
    const preset = ev.target.closest('[data-temp-preset]');
    if (preset) { updateTempDraft(preset.dataset.channel, Number(preset.dataset.tempPreset)); return; }
    const apply = ev.target.closest('[data-temp-apply]');
    if (apply) { commitTemp(apply.dataset.tempApply); return; }
    const fanBtn = ev.target.closest('[data-fan-key]');
    if (fanBtn) { /* reserved for explicit buttons */ }
  });
  async function commitTemp(ch) {
    const p = getPrinter(); if (!p) return;
    if (!temperatureEnabled(p, p.status.capabilities || {})) { toast('当前状态不允许修改温度目标', 'error'); return; }
    const key = 'temp:' + ch; if (S.actionBusy[key]) return;
    const val = S.drafts.temp[ch];
    const err = validateTempValue(p.status, ch, val);
    if (err) { toast(err, 'error'); return; }
    S.actionBusy[key] = true; renderControl(p);
    try {
      await sendControl(p, 'set_temp', { channel: ch, value: val });
      // Keep the draft visible until the printer reports the requested target.
    } catch (e) { toast(e.message || '温度指令发送失败', 'error'); }
    finally { delete S.actionBusy[key]; renderControl(getPrinter() || p); refreshState(true); }
  }
  $('#fanControls').addEventListener('input', function (ev) {
    const range = ev.target.closest('[data-fan-range]'); if (!range) return;
    const row = range.closest('.fan-control-row'); const key = row.dataset.fan; const val = Number(range.value);
    const p = getPrinter(); if (!p) return; const fans = p.status.fans || {}; const percent = fans[key] ? Math.round(Number(fans[key].percent) || 0) : val;
    S.drafts.fan[key] = val; syncFanRow(row, val, percent);
  });
  $('#fanControls').addEventListener('change', async function (ev) {
    const range = ev.target.closest('[data-fan-range]'); if (!range) return;
    const row = range.closest('.fan-control-row'); const key = row.dataset.fan; const val = Number(range.value); const p = getPrinter();
    if (!p || !fanEnabled(p, p.status.capabilities || {})) { toast('当前状态不允许修改风速', 'error'); return; }
    const busyKey = 'fan:' + key; if (S.actionBusy[busyKey]) { renderFanControls(p, true); return; }
    S.drafts.fan[key] = val; syncFanRow(row, val, Math.round(Number(p.status.fans[key].percent) || 0));
    S.actionBusy[busyKey] = true;
    try { await sendControl(p, 'fan', { fan: key, speed: val }); }
    catch (e) { delete S.drafts.fan[key]; toast(e.message || '风速指令发送失败', 'error'); }
    finally { delete S.actionBusy[busyKey]; refreshState(true); const cur = getPrinter(); if (cur) renderControl(cur); }
  });
  $('#lightSwitch').addEventListener('click', function () {
    const p = getPrinter(); if (!p) return; const lamp = p.status.lights && p.status.lights.chamber; if (!lamp) return;
    const want = !lamp.lit;
    runAction('light', async function (pr) { await sendControl(pr, 'light', { on: want }); });
  });
  $('#homeSpeedControl').addEventListener('click', function (ev) {
    const b = ev.target.closest('button[data-speed]'); if (!b || b.disabled) return;
    const lvl = Number(b.dataset.speed);
    runAction('speed', async function (p) { await sendControl(p, 'speed', { level: lvl }); });
  });

  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) { try { await navigator.clipboard.writeText(text); return true; } catch (e) { /* fall through */ } }
    const ta = document.createElement('textarea'); ta.value = text; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.left = '-9999px'; ta.style.top = '0'; document.body.appendChild(ta); ta.select(); ta.setSelectionRange(0, text.length);
    let ok = false; try { ok = document.execCommand('copy'); } catch (e) { ok = false; } document.body.removeChild(ta); return ok;
  }
  /* ───────── live output ───────── */
  function renderLive(p) {
    const live = p.live || { state: 'idle', message: '', frames: 0 }; const push = p.push || { state: 'idle', message: '未配置推流目标' };
    const st = live.state || 'idle';
    const badge = $('#hlsBadge'); badge.dataset.state = st; const badgeSpan = $('span', badge); if (badgeSpan) badgeSpan.textContent = st === 'live' ? 'ON AIR' : st === 'starting' ? 'STARTING' : st === 'error' ? 'ERROR' : 'OFF AIR';
    const dot = $('#hlsDot'); dot.dataset.state = st;
    let title = '直播输出未开启', desc = '按需启动，不直播时不会额外占用转码资源。';
    if (st === 'starting') { title = '正在准备 H.264 直播流…'; desc = live.message || '编码器正在等待相机首帧并写入播放列表。'; }
    else if (st === 'live') { title = '正在直播 · H.264 / HLS'; desc = 'OBS 媒体源可立即拉流；播放列表约每 2 秒更新，适合长时间直播。'; }
    else if (st === 'error') { title = '直播输出异常'; desc = live.message || '请检查 ffmpeg 编码器与相机状态。'; }
    setText('hlsStateTitle', title); setText('hlsStateText', desc);
    const active = st === 'starting' || st === 'live';
    const camEnabled = !!features().camera;
    if (!camEnabled) { title = '实时相机已停用'; desc = '请先在「设置 → 实时相机画面」中启用相机，再开启直播输出。'; setText('hlsStateTitle', title); setText('hlsStateText', desc); }
    const btn = $('#btnHlsToggle'); const media = (S.data && S.data.app && S.data.app.media) || {};
    btn.classList.toggle('is-stop', active);
    btn.innerHTML = icon(active ? 'stop' : 'broadcast') + '<span>' + (active ? '停止直播输出' : st === 'error' ? '重新开启 HLS 直播输出' : '开启 HLS 直播输出') + '</span>';
    const mediaBlock = (!active && (!camEnabled || !media.ffmpeg || !media.libx264)) || !!S.actionBusy.hls;
    btn.disabled = mediaBlock;
    btn.title = !camEnabled ? '实时相机功能已在设置中停用' : (!media.ffmpeg ? '未找到 ffmpeg，无法编码直播流' : (!media.libx264 ? '当前 ffmpeg 缺少 libx264 编码器' : ''));
    const origin = window.location.origin;
    const hlsUrl = origin + (p.urls ? p.urls.hls : '');
    const mjpegUrl = origin + (p.urls ? p.urls.stream : '');
    const hlsEl = $('#hlsUrl'), mjpegEl = $('#mjpegUrl'); hlsEl.textContent = hlsUrl; hlsEl.title = hlsUrl; mjpegEl.textContent = mjpegUrl; mjpegEl.title = mjpegUrl;
    const fps = Number(live.fps) || 15; const kbps = Number(live.bitrate_kbps) || 2500;
    setText('hlsEncoder', 'H.264 · HLS · ' + fps + ' fps');
    setText('hlsFrames', String(live.frames || 0));
    setText('hlsPlaylist', active ? (live.playlist_ready ? '已就绪' : '生成中…') : st === 'error' ? '不可用' : '等待开启');
    setText('hlsBitrate', (kbps / 1000).toFixed(1) + ' Mbps');
    const activeCam = ((p.status && p.status.cameras && p.status.cameras.options) || []).find(function (c) { return c.active; });
    setText('flowInput', p.demo ? '合成演示信号 · DEMO' : (p.model || 'H3C') + ' · ' + ((p.status && p.status.platform === 'h3c') ? 'RTSPS 322' : 'LAN 相机') + (activeCam ? ' · ' + activeCam.label : ''));

    const ps = push.state || 'idle'; const statusEl = $('#pushStatus');
    statusEl.classList.remove('is-live', 'is-starting', 'is-error'); if (ps === 'live') statusEl.classList.add('is-live'); else if (ps === 'starting') statusEl.classList.add('is-starting'); else if (ps === 'error') statusEl.classList.add('is-error');
    let ptext = '未配置推流目标'; if (ps === 'starting') ptext = '正在连接 ' + (push.target || '推流服务器') + ' …'; else if (ps === 'live') ptext = '正在转发 → ' + (push.target || '') + ' · 已送入 ' + (push.frames || 0) + ' 帧'; else if (ps === 'error') ptext = push.message || '推流连接异常'; else if (ps === 'idle' && push.target) ptext = push.message || '推流已停止';
    const span = $('span', statusEl); if (span) span.textContent = ptext;
    const pushActive = ps === 'starting' || ps === 'live';
    show($('#btnPushStart'), !pushActive); show($('#btnPushStop'), pushActive);
    $('#btnPushStart').disabled = !!S.actionBusy.push || !camEnabled || !media.ffmpeg || !media.libx264; $('#btnPushStop').disabled = !!S.actionBusy.push;
    $('#pushUrlInput').disabled = pushActive || !camEnabled;
    $('#btnPushStart').title = !camEnabled ? '实时相机功能已在设置中停用' : (!media.libx264 ? '需要带 libx264 的 ffmpeg' : '');
  }
  async function toggleHls() {
    const p = getPrinter(); if (!p || S.actionBusy.hls) return;
    const active = ['starting', 'live'].indexOf(p.live && p.live.state) >= 0 || (p.live && p.live.enabled);
    S.actionBusy.hls = true; const btn = $('#btnHlsToggle'); btn.disabled = true;
    try {
      const res = await post(active ? '/api/live/stop' : '/api/live/start', { serial: p.serial });
      if (active) toast('直播输出已停止', 'success');
      else if (res.live && res.live.state === 'error') toast(res.live.message || '无法开启直播输出', 'error');
      else toast('直播编码器已启动，等待首帧写入播放列表…', 'info');
    } catch (e) { toast(e.message || '直播输出操作失败', 'error'); }
    finally { delete S.actionBusy.hls; await refreshState(true); renderAll(); }
  }
  $('#btnHlsToggle').addEventListener('click', toggleHls);
  $('#btnPushStart').addEventListener('click', async function () {
    const p = getPrinter(); if (!p || S.actionBusy.push) return;
    const url = $('#pushUrlInput').value.trim(); if (!url) { toast('请填写 RTMP / RTMPS / SRT 推流地址', 'error'); $('#pushUrlInput').focus(); return; }
    S.actionBusy.push = true; $('#btnPushStart').disabled = true;
    try {
      const res = await post('/api/live/push', { serial: p.serial, url: url });
      if (res.push && ['starting', 'live'].indexOf(res.push.state) >= 0) { $('#pushUrlInput').value = ''; toast('已开始向 ' + (res.push.target || '推流目标') + ' 转发', 'success'); }
      else toast((res.push && res.push.message) || '推流启动失败', 'error');
    } catch (e) { toast(e.message || '推流启动失败', 'error'); }
    finally { delete S.actionBusy.push; await refreshState(true); renderAll(); }
  });
  $('#btnPushStop').addEventListener('click', async function () {
    const p = getPrinter(); if (!p || S.actionBusy.push) return;
    S.actionBusy.push = true; this.disabled = true;
    try { await post('/api/live/push/stop', { serial: p.serial }); toast('已停止 RTMP / SRT 转发', 'success'); } catch (e) { toast(e.message || '停止推流失败', 'error'); }
    finally { delete S.actionBusy.push; await refreshState(true); renderAll(); }
  });
  document.addEventListener('click', async function (ev) {
    const btn = ev.target.closest('[data-copy-target]'); if (!btn) return;
    const target = document.getElementById(btn.dataset.copyTarget); if (!target) return;
    const ok = await copyText(target.textContent);
    if (ok) { const old = btn.innerHTML; btn.classList.add('is-copied'); btn.innerHTML = icon('check'); toast(btn.dataset.copyTarget === 'hlsUrl' ? '已复制 HLS 直播地址' : '已复制 MJPEG 实时流地址', 'success'); setTimeout(function () { btn.classList.remove('is-copied'); btn.innerHTML = old; }, 1500); }
    else toast('复制失败，请手动选择地址复制', 'error');
  });

  /* ───────── dialogs ───────── */
  function openDialog(dlg) { if (dlg && !dlg.open) { try { dlg.showModal(); } catch (e) { dlg.setAttribute('open', ''); } } }
  function closeDialog(dlg) { if (dlg && dlg.open) dlg.close(); }
  function confirmDialog(title, message, okLabel) {
    return new Promise(function (resolve) {
      S.confirmResolve = resolve; setText('confirmTitle', title); setText('confirmMessage', message); setText('confirmOk', okLabel || '确认');
      const iconBox = $('#confirmIcon'); if (iconBox) iconBox.innerHTML = icon('info');
      openDialog($('#confirmDialog'));
    });
  }
  function settleConfirm(value) { const r = S.confirmResolve; S.confirmResolve = null; closeDialog($('#confirmDialog')); if (r) r(value); }
  $('#confirmOk').addEventListener('click', function () { settleConfirm(true); });
  $('#confirmCancel').addEventListener('click', function () { settleConfirm(false); });
  $('#confirmDialog').addEventListener('cancel', function (ev) { ev.preventDefault(); settleConfirm(false); });
  $('#confirmDialog').addEventListener('click', function (ev) { if (ev.target === this) settleConfirm(false); });

  function renderSettings(p) {
    if (!S.data) return;
    const f = features(); const app = S.data.app;
    const cam = $('#prefCamera'), ctl = $('#prefControl');
    cam.setAttribute('aria-checked', f.camera ? 'true' : 'false'); ctl.setAttribute('aria-checked', f.control ? 'true' : 'false');
    const pn = $('#prefNotify'), pns = $('#prefNotifySound'), pnv = $('#prefNotifyVoice');
    if (pn) pn.setAttribute('aria-checked', S.notify.desktop ? 'true' : 'false');
    if (pns) pns.setAttribute('aria-checked', S.notify.sound ? 'true' : 'false');
    if (pnv) pnv.setAttribute('aria-checked', S.notify.voice ? 'true' : 'false');
    setText('settingsVersion', app.version); setText('appVersion', app.version);
    const nameEl = $('#settingsDeviceName'), metaEl = $('#settingsDeviceMeta'), remove = $('#btnRemoveDevice'), refreshBtn = $('#btnRefreshFromSettings');
    if (p) { nameEl.textContent = p.name; metaEl.textContent = (p.machine || p.model || 'Bambu') + ' · ' + p.ip + ' · SN ' + p.serial + (p.demo ? ' · 离线演示' : ''); }
    else { nameEl.textContent = '未选择打印舱'; metaEl.textContent = '添加局域网打印机后可在此查看'; }
    show(remove, !!(p && !p.demo)); refreshBtn.disabled = !p;
  }
  $('#btnOpenSettings').addEventListener('click', function () { renderSettings(getPrinter()); openDialog($('#settingsDialog')); });
  $('#btnCloseSettings').addEventListener('click', function () { closeDialog($('#settingsDialog')); });
  $('#settingsDialog').addEventListener('click', function (ev) { if (ev.target === this) closeDialog(this); });
  async function toggleFeature(name) {
    const btn = name === 'camera' ? $('#prefCamera') : $('#prefControl'); if (!btn || btn.disabled) return;
    const want = !features()[name]; btn.disabled = true;
    try {
      const payload = {}; payload[name] = want; await post('/api/features', payload);
      toast(name === 'camera' ? (want ? '实时相机已启用' : '实时相机已停用，直播输出一并停止') : (want ? '控制已启用 · 仅白名单内的任务、温度、风速与灯光' : '控制已停用 · 当前为纯只读监控'), 'success');
      if (name === 'camera' && !want) { S.cameraPlayRequested = false; S.cameraPosterReady = false; clearCamera(); }
      await refreshState(true);
    } catch (e) { toast(e.message || '保存设置失败', 'error'); }
    finally { btn.disabled = false; renderAll(); }
  }
  $('#prefCamera').addEventListener('click', function () { toggleFeature('camera'); });
  $('#prefControl').addEventListener('click', function () { toggleFeature('control'); });
  $('#prefNotify').addEventListener('click', function () { toggleNotify('desktop'); });
  $('#prefNotifySound').addEventListener('click', function () { toggleNotify('sound'); });
  $('#prefNotifyVoice').addEventListener('click', function () { toggleNotify('voice'); });
  $('#btnRemoveDevice').addEventListener('click', async function () {
    const p = getPrinter(); if (!p || p.demo) return;
    const ok = await confirmDialog('移除这台打印舱？', '将从本机配置中删除「' + p.name + '」的地址与访问码，并停止监控。打印机本身及其打印任务不受影响，之后可重新添加。', '移除');
    if (!ok) return;
    try {
      const res = await fetch('/api/printers?serial=' + encodeURIComponent(p.serial), { method: 'DELETE' });
      const data = await res.json().catch(function () { return {}; }); if (!res.ok) throw new Error(data.error || '移除失败');
      S.cameraPlayRequested = false; S.cameraPosterReady = false; clearCamera(); closeDialog($('#settingsDialog')); S.serial = null; localStorage.removeItem('bambu-deck.serial'); S.deviceSig = ''; toast('已移除打印舱 ' + p.name, 'success'); await refreshState(true);
    } catch (e) { toast(e.message || '移除失败', 'error'); }
  });

  /* ───────── add printer ───────── */
  function switchAddTab(tab) {
    $$('.modal-tab').forEach(function (b) { b.classList.toggle('is-active', b.dataset.addTab === tab); });
    show($('#addPaneScan'), tab === 'scan'); show($('#addPaneManual'), tab === 'manual');
  }
  function resetAddForm() { $('#fieldName').value = ''; $('#fieldIp').value = ''; $('#fieldSerial').value = ''; $('#fieldCode').value = ''; show($('#addError'), false); }
  function openAddDialog() {
    if (!S.data) return;
    if (S.data.app.demo) { toast('当前为离线演示模式。用 python bambu_monitor.py 启动实际服务后，即可接入真实局域网打印机。', 'info'); return; }
    resetAddForm(); switchAddTab('scan'); if (S.scanResults == null) renderScanResults(); openDialog($('#addDialog'));
  }
  function closeAddDialog() { closeDialog($('#addDialog')); $('#fieldCode').value = ''; }
  function renderScanResults() {
    const box = $('#scanResults'); if (!box) return; box.textContent = '';
    if (S.scanning) { const div = document.createElement('div'); div.className = 'scan-placeholder'; div.textContent = '正在监听 SSDP 公告并探测本网段 8883 端口…'; box.appendChild(div); return; }
    if (!S.scanResults) { const div = document.createElement('div'); div.className = 'scan-placeholder'; div.textContent = '尚未扫描 · 扫描只读取设备公告，不会修改打印机。'; box.appendChild(div); return; }
    if (!S.scanResults.length) { const div = document.createElement('div'); div.className = 'scan-placeholder'; div.textContent = '没有发现设备。请确认打印机已开机并在 LAN 模式；Docker bridge 网络下 SSDP 组播无法跨网段，请切换到「手动填写」，输入打印机 IP、序列号与访问码。'; box.appendChild(div); return; }
    S.scanResults.forEach(function (d, idx) {
      const btn = document.createElement('button'); btn.type = 'button'; btn.className = 'scan-result'; btn.dataset.index = String(idx);
      const left = document.createElement('div'); const strong = document.createElement('strong'); strong.textContent = d.name || d.serial || 'Bambu 设备'; const small = document.createElement('small'); small.textContent = d.ip + '  ·  ' + (d.model_name || d.model || 'Bambu') + (d.serial ? '  ·  ' + d.serial : '  ·  序列号待填写'); left.appendChild(strong); left.appendChild(small);
      const right = document.createElement('span'); right.innerHTML = '填入资料 ' + icon('arrow'); btn.appendChild(left); btn.appendChild(right); box.appendChild(btn);
    });
  }
  async function runScan() {
    if (S.scanning) return; S.scanning = true; const btn = $('#btnScanNow'); btn.disabled = true; const original = btn.innerHTML; btn.innerHTML = icon('refresh', 'spin') + '<span>正在扫描局域网…</span>'; $('.scan-radar').classList.add('is-scanning'); renderScanResults();
    try { const res = await api('/api/discover?timeout=3.2'); S.scanResults = res.devices || []; }
    catch (e) { S.scanResults = []; toast(e.message || '扫描失败', 'error'); }
    finally { S.scanning = false; btn.disabled = false; btn.innerHTML = original; $('.scan-radar').classList.remove('is-scanning'); renderScanResults(); }
  }
  $$('.modal-tab').forEach(function (b) { b.addEventListener('click', function () { switchAddTab(b.dataset.addTab); }); });
  $('#btnScanNow').addEventListener('click', runScan);
  $('#scanResults').addEventListener('click', function (ev) {
    const btn = ev.target.closest('.scan-result'); if (!btn || S.scanning || !S.scanResults) return; const d = S.scanResults[Number(btn.dataset.index)]; if (!d) return;
    $('#fieldName').value = d.name || ''; $('#fieldIp').value = d.ip || ''; $('#fieldSerial').value = d.serial || ''; $('#fieldCode').value = ''; switchAddTab('manual'); setTimeout(function () { if (d.serial) $('#fieldCode').focus(); else $('#fieldSerial').focus(); }, 80);
  });
  $('#btnAddTop').addEventListener('click', openAddDialog);
  $('#btnAddSide').addEventListener('click', openAddDialog);
  $('#btnEmptyAdd').addEventListener('click', openAddDialog);
  $('#btnCloseAdd').addEventListener('click', closeAddDialog);
  $('#btnAddCancel').addEventListener('click', closeAddDialog);
  $('#addDialog').addEventListener('click', function (ev) { if (ev.target === this) closeAddDialog(); });
  $('#addDialog').addEventListener('close', function () { $('#fieldCode').value = ''; });
  $('#addForm').addEventListener('submit', async function (ev) {
    ev.preventDefault();
    const btn = $('#btnAddSubmit'); if (btn.disabled) return; show($('#addError'), false);
    const body = { name: $('#fieldName').value.trim(), ip: $('#fieldIp').value.trim(), serial: $('#fieldSerial').value.trim(), access_code: $('#fieldCode').value.trim() };
    if (!body.ip || !body.serial || !body.access_code) { show($('#addError'), true); setText('addError', '请填写 IP 地址、打印机序列号和访问码。'); return; }
    btn.disabled = true; const old = btn.innerHTML; btn.innerHTML = icon('refresh', 'spin') + '<span>正在连接局域网设备…</span>';
    try {
      const res = await post('/api/printers', body); const created = res.printer; if (!created) throw new Error('服务未返回新设备');
      closeAddDialog(); resetAddForm(); S.deviceSig = ''; await refreshState(true); S.serial = created.serial; localStorage.setItem('bambu-deck.serial', created.serial); selectDevice(created.serial, true); toast('已接入 ' + created.name + ' · 局域网直连已启动', 'success');
    } catch (e) { show($('#addError'), true); setText('addError', e.message || '接入失败，请检查信息后重试'); }
    finally { btn.disabled = false; btn.innerHTML = old; }
  });

  /* ───────── global bindings ───────── */
  $$('.nav-item').forEach(function (b) { b.addEventListener('click', function () { setView(b.dataset.view); }); });
  document.addEventListener('click', function (ev) { const go = ev.target.closest('[data-goto]'); if (go) setView(go.dataset.goto); });
  $('#deviceList').addEventListener('click', function (ev) { const d = ev.target.closest('.device-item'); if (d) selectDevice(d.dataset.serial); });
  $('#btnOpenSidebar').addEventListener('click', function () { document.body.classList.add('sidebar-open'); });
  $('#sidebarScrim').addEventListener('click', closeSidebar);
  $('#btnCloseSidebar').addEventListener('click', closeSidebar);
  $('#btnTheme').addEventListener('click', function () { applyTheme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light'); });
  $('#btnEmptyDemo').addEventListener('click', function () { window.open('/tutorial', '_blank', 'noopener'); });
  async function manualRefresh() {
    const p = getPrinter(); if (!p) return; const btn = $('#btnRefresh'); btn.classList.add('is-spinning');
    try { await post('/api/refresh', { serial: p.serial }); toast(p.demo ? '演示数据已刷新' : '已请求打印机推送全量状态快照', 'success'); } catch (e) { toast(e.message || '刷新失败', 'error'); }
    finally { setTimeout(function () { btn.classList.remove('is-spinning'); }, 600); }
  }
  $('#btnRefresh').addEventListener('click', manualRefresh);
  $('#btnRefreshFromSettings').addEventListener('click', manualRefresh);
  document.addEventListener('keydown', function (ev) {
    const tag = (ev.target && ev.target.tagName) || ''; if (['INPUT', 'TEXTAREA', 'SELECT'].indexOf(tag) >= 0 || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (document.querySelector('dialog[open]')) return;
    if (ev.key === '1' || ev.key === '2' || ev.key === '3') { setView(['overview', 'control', 'live'][Number(ev.key) - 1]); }
    else if (ev.key.toLowerCase() === 'r') manualRefresh();
  });
  window.addEventListener('beforeunload', clearCamera);
  // Fast-window lifecycle: tell the single-file server this monitor page is alive/closing.
  function windowBeat() { try { fetch('/api/window-heartbeat', { method: 'POST', cache: 'no-store', keepalive: true }).catch(function () {}); } catch (e) { /* noop */ } }
  function windowBye() { try { if (navigator.sendBeacon) navigator.sendBeacon('/api/window-close', '{}'); else fetch('/api/window-close', { method: 'POST', cache: 'no-store', keepalive: true }).catch(function () {}); } catch (e) { /* noop */ } }
  windowBeat(); setInterval(windowBeat, 2000);
  window.addEventListener('beforeunload', windowBye);
  window.addEventListener('pagehide', windowBye);

  /* ───────── event notifications (desktop / sound / voice) ───────── */
  function loadNotify() {
    try { const o = JSON.parse(localStorage.getItem('bambu-deck.notify') || '{}'); return { desktop: !!o.desktop, sound: o.sound !== false, voice: !!o.voice }; }
    catch (e) { return { desktop: false, sound: true, voice: false }; }
  }
  function saveNotify() { try { localStorage.setItem('bambu-deck.notify', JSON.stringify(S.notify)); } catch (e) {} }
  async function toggleNotify(key) {
    let want = !S.notify[key];
    if (key === 'desktop' && want) {
      if (!('Notification' in window)) { toast('当前浏览器不支持桌面通知；仍可用提示音与语音提醒', 'error'); return; }
      if (!window.isSecureContext) { toast('当前地址不是 localhost/HTTPS：浏览器不允许桌面通知。请用 http://127.0.0.1:8770 打开，或改用提示音/语音提醒', 'error'); return; }
      if (Notification.permission === 'denied') { toast('浏览器已阻止本站通知：点地址栏左侧图标 → 网站设置 → 通知 → 允许，然后再回来开启一次', 'error'); return; }
      if (Notification.permission !== 'granted') {
        let perm = 'denied';
        try { perm = await Notification.requestPermission(); } catch (e) {}
        if (perm !== 'granted') { toast(perm === 'denied' ? '浏览器拒绝了通知权限（可能之前点了“阻止”）：请到地址栏左侧图标 → 网站设置 → 通知 → 允许后再试' : '没有获得通知权限；可改用提示音/语音提醒', 'error'); return; }
      }
    }
    S.notify[key] = want; saveNotify();
    if (key === 'desktop' && want) { try { new Notification('Bambu Deck 通知已开启', { body: '打印完成 / 异常 / 暂停时会在这里提醒' }); } catch (e) {} }
    toast('通知设置已保存', 'success');
    renderSettings(getPrinter());
  }
  let notifyAudio = null;
  function notifyBeep(kind) {
    try {
      notifyAudio = notifyAudio || new (window.AudioContext || window.webkitAudioContext)();
      const ac = notifyAudio; if (ac.state === 'suspended') ac.resume();
      const notes = kind === 'success' ? [880, 1175] : kind === 'error' ? [440, 294] : [660];
      notes.forEach(function (freq, i) {
        const t0 = ac.currentTime + i * 0.16, o = ac.createOscillator(), g = ac.createGain();
        o.type = 'sine'; o.frequency.value = freq;
        g.gain.setValueAtTime(0.0001, t0); g.gain.exponentialRampToValueAtTime(0.16, t0 + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.28);
        o.connect(g); g.connect(ac.destination); o.start(t0); o.stop(t0 + 0.3);
      });
    } catch (e) {}
  }
  function notifySpeak(text) {
    if (!S.notify.voice || !text || !('speechSynthesis' in window)) return;
    try { const u = new SpeechSynthesisUtterance(text); u.lang = 'zh-CN'; u.rate = 1.05; u.volume = 0.9; window.speechSynthesis.cancel(); window.speechSynthesis.speak(u); } catch (e) {}
  }
  function eventNotify(kind, title, body) {
    toast(title + (body ? ' · ' + body : ''), kind === 'error' ? 'error' : kind === 'success' ? 'success' : 'info');
    if (S.notify.desktop && 'Notification' in window && Notification.permission === 'granted') {
      try { new Notification(title, { body: body || '', tag: 'bambu-deck-' + kind }); } catch (e) {}
    }
    if (S.notify.sound) notifyBeep(kind);
    if (S.notify.voice) notifySpeak(title);
  }
  function checkNotifyEvents(data) {
    const printers = data.printers || [];
    printers.forEach(function (p) {
      const st = p.status || {}; const prev = S.notifyPrev[p.serial];
      const cur = { state: String(st.state || ''), connected: !!p.connected, task: String(st.task || '') };
      if (prev) {
        if (prev.connected && !cur.connected) eventNotify('error', '打印机断连', p.name || p.serial);
        else if (prev.state !== cur.state) {
          if (cur.state === 'FINISHED') eventNotify('success', '打印完成', cur.task || p.name || '');
          else if (cur.state === 'FAILED') eventNotify('error', '打印异常', cur.task || p.name || '');
          else if (cur.state === 'PAUSED' && prev.state === 'RUNNING') eventNotify('info', '打印已暂停', cur.task || p.name || '');
        }
      }
      S.notifyPrev[p.serial] = cur;
    });
  }

  /* ───────── render orchestrator & boot ───────── */
  function updateDocumentTitle(p) {
    let title = 'Bambu Deck · 局域网打印舱';
    if (p && S.data) {
      const s = p.status || {};
      const name = p.name || p.serial || '';
      if (!p.connected) title = '离线 · ' + name + ' — Bambu Deck';
      else if (s.state === 'RUNNING') title = Math.round(Number(s.progress) || 0) + '% · ' + (s.task || name) + ' — Bambu Deck';
      else if (s.state === 'PAUSED') title = '已暂停 · ' + (s.task || name) + ' — Bambu Deck';
      else if (s.state === 'FINISHED') title = '打印完成 · ' + name + ' — Bambu Deck';
      else if (s.state === 'FAILED') title = '打印异常 · ' + name + ' — Bambu Deck';
      else title = name + ' — Bambu Deck';
    }
    if (document.title !== title) document.title = title;
  }

  function renderAll() {
    if (!S.data) return;
    const app = S.data.app; setText('appVersion', app.version); setText('settingsVersion', app.version);
    show($('#demoRibbon'), !!app.demo);
    renderDevices();
    const p = getPrinter();
    updateDocumentTitle(p);
    show($('#emptyState'), !p); show($('#overviewContent'), !!p);
    [$('#controlContent'), $('.live-layout'), $('.telemetry-stats'), $('.telemetry-grid')].forEach(function (el) { if (el) el.classList.toggle('hidden', !p); });
    if (!p) {
      S.cameraPlayRequested = false; S.cameraPosterReady = false; clearCamera(); if (S.view !== 'overview') setView('overview', true); renderSettings(null); return;
    }
    // Always reconcile the camera session (play/pause/stop is tied to data, not just the visible DOM).
    renderCamera(p);
    // v3.9: hidden tabs no longer rebuild their DOM every second; the selected tab renders immediately in setView().
    if (S.view === 'overview') renderOverview(p);
    else if (S.view === 'control') renderControl(p);
    else if (S.view === 'live') renderLive(p);
    renderJobControl(p, !!features().control && p.connected);
    if ($('#settingsDialog').open) renderSettings(p);
  }

  // v3.4: official Bambu Studio-style neutral light console is the default.
  // A new key retires earlier warm/H3C stored choices; nightly dark remains optional.
  applyTheme(localStorage.getItem('bambu-deck.theme.studio') === 'dark' ? 'dark' : 'light');
  updateClock(); setInterval(updateClock, 1000);
  let initialView = localStorage.getItem('bambu-deck.view') || 'overview';
  try { const qv = new URLSearchParams(location.search).get('view'); if (qv && VIEW_META[qv]) initialView = qv; } catch (e) {}
  setView(initialView, true);
  refreshState(false);
  // While live video is playing, poll state every 2s (temperature/progress are slow signals)
  // so full-page DOM refreshes do not collide with ~1s IDR / WebCodecs decoding.
  (function schedulePoll() {
    setTimeout(function () {
      if (!document.hidden) refreshState(true);
      schedulePoll();
    }, S.cameraPlayRequested ? 2000 : 1000);
  })();
  document.addEventListener('visibilitychange', function () { if (!document.hidden) refreshState(true); });
})();