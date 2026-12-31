"use strict";
// Lồng tiếng trong khi xem: phát các câu TTS ngay khi server đọc xong, trộn với âm nền bằng Web Audio.
// Thời gian đi theo video; mọi nguồn âm được đặt lịch trên cùng một AudioContext để không lệch nhau.
const Live = (() => {
  const AHEAD = 25, BEHIND = 10;       // giây tải trước / giữ lại
  const RESUME = 3;                    // có sẵn ngần này giây mới phát tiếp sau khi phải chờ
  const DRIFT = 0.08;
  const val = (name) => $(`[data-mix=${name}]`).valueAsNumber, amp = (db) => 10 ** (db / 20);
  let ctx = null, g = null;            // các nút âm thanh, tạo một lần vì video chỉ nối được một lần
  let s = null;                        // phiên hiện tại
  let on = false, waiting = false, anchor = null, stripReload = 0;
  const buffers = new Map();           // khóa -> {buf} hoặc {buf: null} khi đang tải
  const playing = new Map();           // khóa -> {node, from, to, voice} theo giờ của ctx

  function graph() {
    if (ctx) return;
    ctx = new AudioContext({ sampleRate: 44100 }); // đúng tần số của âm nền, để các đoạn nối liền nhau từng mẫu
    const gain = (to, v = 1) => { const n = ctx.createGain(); n.gain.value = v; n.connect(to); return n; };
    // Bộ nén của Web Audio tự bù thêm 1,7 dB ở mức này nên phải hạ lại.
    const limiter = ctx.createDynamicsCompressor();
    Object.entries({ threshold: -3, knee: 0, ratio: 20, attack: 0.002, release: 0.1 }).forEach(([k, v]) => (limiter[k].value = v));
    limiter.connect(gain(ctx.destination, amp(-1.71)));
    const duck = gain(limiter), level = gain(duck), highpass = ctx.createBiquadFilter();
    highpass.type = "highpass"; highpass.Q.value = -3.01; highpass.connect(level);
    g = { duck, level, highpass, stem: gain(highpass), voice: gain(limiter), video: gain(highpass, 0), plain: gain(ctx.destination) };
    const src = ctx.createMediaElementSource(video);
    src.connect(g.video); src.connect(g.plain); // plain: đường đi khi không lồng tiếng, giữ nguyên âm gốc
  }

  const strip = () => $("#strip").checked && !!S.media?.info.acodec;
  const set = (param, v) => param.setTargetAtTime(v, ctx.currentTime, 0.02);
  function levels() {
    if (!ctx) return;
    const vol = video.muted ? 0 : video.volume; // thẻ video tự áp âm lượng cho phần tiếng của nó
    set(g.plain.gain, on ? 0 : 1); set(g.video.gain, on && !strip() ? 1 : 0); set(g.stem.gain, vol);
    set(g.voice.gain, vol * amp(val("voice_db"))); set(g.level.gain, amp(val("background_db"))); set(g.highpass.frequency, val("highpass"));
    duck();
  }
  // Hạ nền theo lịch các câu đang và sắp phát. Vào nhanh, ra chậm như bản mix.
  function duck() {
    const p = g.duck.gain, now = ctx.currentTime, low = amp(-val("duck_db"));
    const speech = [...playing.values()].filter((x) => x.voice && x.to > now).sort((a, b) => a.from - b.from);
    p.cancelScheduledValues(now);
    if (!speech.length || speech[0].from > now) p.setTargetAtTime(1, now, 0.12);
    for (const x of speech) { p.setTargetAtTime(low, Math.max(now, x.from - 0.03), 0.015); p.setTargetAtTime(1, x.to, 0.12); }
  }

  function flush(only = () => true) {
    for (const [key, x] of playing) if (only(key)) { x.node.onended = null; x.node.stop(); x.node.disconnect(); playing.delete(key); }
    if (ctx) duck();
  }

  // ── Dữ liệu từ server ──
  const stemReady = (t) => { // giây âm nền liền mạch tính từ t
    if (!strip()) return s.duration;
    if (!s.stem) return t;
    let k = Math.floor(t / s.stem.chunk);
    while (s.stem.done[k] === "1") k++;
    return k >= s.stem.done.length ? s.duration : Math.max(t, k * s.stem.chunk);
  };
  const ready = (t) => (t < s.from ? t : Math.min(s.ready, stemReady(t)));

  function needed(a, b) { // các đoạn âm cần có trong khoảng [a, b] của video
    const out = [];
    s.clips.forEach((c, n) => { if (c.length && c.at < b && c.at + c.length > a) out.push({ key: `c${s.gen}/${n}`, url: `/api/live/${s.id}/clip/${s.gen}/${n}`, at: c.at, length: c.length, voice: true }); });
    if (strip() && s.stem) {
      const len = s.stem.chunk, db = val("strip_db");
      for (let k = Math.max(0, Math.floor(a / len)); k < s.stem.done.length && k * len < b; k++) if (s.stem.done[k] === "1") out.push({ key: `s${db}/${k}`, url: `/api/media/${s.media.id}/stem/${k}?strip_db=${db}`, at: k * len, length: len, voice: false });
    }
    return out;
  }
  async function load(x) {
    const slot = { buf: null };
    buffers.set(x.key, slot);
    try {
      const r = await fetch(x.url);
      if (!r.ok) throw new Error();
      slot.buf = await ctx.decodeAudioData(await r.arrayBuffer());
    } catch { setTimeout(() => { if (buffers.get(x.key) === slot) buffers.delete(x.key); }, 1000); } // lần sau thử lại
  }
  const has = (x) => !!buffers.get(x.key)?.buf;

  function take(me, r) {
    if (s !== me || r.gen < me.gen) return;
    if (r.gen !== me.gen || r.after === 0) me.clips = [];
    if (r.after > me.clips.length) return;
    me.clips.length = r.after; me.clips.push(...r.clips);
    me.gen = r.gen; me.ready = r.ready;
  }
  async function poll(me) {
    while (s === me) {
      try {
        const gen = me.gen;
        if (!me.seeking && me.ready < me.duration) {
          const r = await api("GET", `/api/live/${me.id}?gen=${gen}&after=${me.clips.length}`);
          if (!me.seeking && gen === me.gen) take(me, r);
        }
        if (strip() && me.separating && (!me.stem || me.stem.done.includes("0"))) me.stem = await api("GET", `/api/media/${me.media.id}/stem`);
      } catch { /* lỗi thật sẽ hiện qua job; mất mạng thoáng qua thì lần sau hỏi lại */ }
      await new Promise((r) => setTimeout(r, 400));
    }
  }
  async function moved() { // người dùng tua
    flush(); anchor = null;
    const me = s, t = video.currentTime;
    if (!me) return;
    if (t < me.from || t > me.ready) {
      const seq = (me.seeking = {});
      me.clips = []; me.from = t; me.ready = t;
      try {
        const r = await api("POST", `/api/live/${me.id}/seek`, { position: t });
        if (me.seeking === seq) take(me, r);
      } catch (e) { fail(me, e); }
      if (me.seeking === seq) me.seeking = null;
    }
    if (strip() && stemReady(t) <= t) separate(me).catch((e) => fail(me, e));
  }
  // Bỏ thoại cả video từ vị trí đang xem; đang chạy sẵn thì chỉ đổi vị trí.
  async function separate(me) {
    const go = () => post(`/api/media/${me.media.id}/separate`, { position: video.currentTime })();
    if (me.separating) return go();
    me.separating = true;
    while (S.job["job-separate"]) await new Promise((r) => setTimeout(r, 200)); // lượt của phiên trước đang dừng
    if (s !== me) return;
    const r = await runJob("#job-separate", async () => { const j = await go(); me.sepJob = j.job; return j; }).finally(() => { me.separating = false; });
    if (s !== me) return;
    if (r) me.stem = r;
    else { $("#strip").checked = false; stripChanged(); } // bấm Hủy
  }

  // ── Phát ──
  function schedule(t) {
    if (anchor === null) anchor = ctx.currentTime - t;
    let changed = false;
    for (const x of needed(t, t + AHEAD)) {
      if (playing.has(x.key) || !has(x)) continue;
      const now = ctx.currentTime, when = anchor + x.at, skip = Math.max(0, now + 0.005 - when), buffer = buffers.get(x.key).buf;
      if (skip >= buffer.duration) continue;
      const node = ctx.createBufferSource();
      node.buffer = buffer; node.connect(x.voice ? g.voice : g.stem); node.start(when + skip, skip);
      node.onended = () => playing.delete(x.key);
      playing.set(x.key, { node, from: when + skip, to: when + buffer.duration, voice: x.voice });
      changed = changed || x.voice;
    }
    if (changed) duck();
  }
  function tick() {
    if (!s || !on) return;
    const t = video.currentTime, end = ready(t);
    for (const x of needed(t - 1, t + AHEAD)) if (!buffers.has(x.key)) load(x);
    const near = new Set(needed(t - BEHIND, t + AHEAD).map((x) => x.key));
    for (const key of buffers.keys()) if (!near.has(key)) buffers.delete(key);
    const enough = (sec) => end >= Math.min(t + sec, s.duration - 0.05) && needed(t, t + Math.min(sec, 1)).every(has);
    if (waiting) {
      if (enough(RESUME) && !$("#view-media").hidden) { waiting = false; ctx.resume(); video.play().catch(() => {}); }
    } else if (!video.paused && !video.seeking) {
      if (!enough(0.3)) { waiting = true; video.pause(); flush(); anchor = null; }
      else if (video.readyState >= 3 && ctx.state === "running") {
        if (anchor !== null && Math.abs(ctx.currentTime - t - anchor) > DRIFT) { flush(); anchor = null; }
        schedule(t);
      }
    }
    $("#live-status").textContent = `${waiting ? "Đang chờ giọng đọc… " : ""}${end >= s.duration - 0.05 ? "Đã sẵn sàng tới hết video." : `Nghe được tới ${clock(end * 1000)}.`}`;
  }
  setInterval(tick, 100);
  const halt = () => { if (on) { flush(); anchor = null; } };
  for (const ev of ["pause", "waiting", "ended"]) video.addEventListener(ev, halt);
  video.addEventListener("seeking", halt);
  video.addEventListener("seeked", () => { if (s && on) moved(); });
  video.addEventListener("play", () => ctx?.resume());
  video.addEventListener("volumechange", levels);
  video.addEventListener("ratechange", () => { if (on && video.playbackRate !== 1) { video.playbackRate = 1; note("#live-note", "Lồng tiếng trực tiếp chỉ chạy ở tốc độ 1x."); } });
  $$("[data-mix]").forEach((i) => i.addEventListener("input", () => {
    if (i.dataset.mix !== "strip_db") return levels();
    clearTimeout(stripReload); stripReload = setTimeout(() => flush((key) => key[0] === "s"), 250);
  }));
  function stripChanged() {
    $("#strip-field").hidden = !$("#strip").checked;
    if (!s) return;
    if (on) { flush((key) => key[0] === "s"); levels(); }
    if (strip() && stemReady(video.currentTime) < s.duration) separate(s).catch((e) => fail(s, e));
  }
  $("#strip").onchange = stripChanged;

  // ── Phiên ──
  function use(active) { // app.js gọi khi đổi track đang nghe
    active = active && !!s;
    if (active === on) return;
    on = active; waiting = false; anchor = null; flush();
    if (on) { video.playbackRate = 1; moved(); }
    levels();
  }
  function stop() {
    const me = s; if (!me) return;
    for (const id of [me.id, me.sepJob]) if (id) api("POST", `/api/jobs/${id}/cancel`).catch(() => {});
    if (waiting) waiting = false; else video.pause();
    s = null; buffers.clear();
    selectTrack("orig"); $("#live-status").textContent = ""; refresh();
  }
  function fail(me, e) { if (s !== me || !me) return; stop(); note("#live-note", e.message, "error"); }

  async function start() {
    graph(); ctx.resume(); // phải nằm ngay trong cú bấm, nếu không trình duyệt chặn tiếng
    await applyOutput();
    if (!S.cues.length) throw new Error("Chưa có phụ đề tiếng Việt. Dịch ở tab 2 hoặc mở file .srt đã dịch.");
    if (!$("#voice").value) throw new Error("Chưa có voice. Chờ nạp xong hoặc bấm Làm mới ở tab TTS.");
    note("#live-note", "");
    const me = { media: S.media, duration: S.media.info.duration, rev: S.rev, from: video.currentTime, ready: 0, gen: 0, clips: [], stem: null };
    if (me.from >= me.duration - 1) { me.from = 0; video.currentTime = 0; }
    try {
      const r = await runJob("#job-live", async () => {
        const j = await post("/api/live", { ...renderBody(), position: me.from })();
        me.id = j.job; s = me; me.ready = me.from;
        poll(me); selectTrack("live"); waiting = true; refresh();
        if (strip()) separate(me).catch((e) => fail(me, e));
        return j;
      });
      if (s !== me) return;
      if (!r) return stop(); // bấm Hủy
      showTrack(r, me.rev, me.media);
      note("#live-note", "Đã đọc xong toàn bộ. Track TTS đầy đủ đã sẵn sàng để xuất ở dưới.");
    } catch (e) { if (s === me) fail(me, e); else throw e; }
  }
  let starting = false;
  $("#live").onclick = async () => {
    if (s) return stop();
    if (starting) return;
    starting = true;
    try { await start(); } catch (e) { note("#live-note", e.message, "error"); }
    starting = false; refresh();
  };
  return { use, stop, get session() { return s; } };
})();
