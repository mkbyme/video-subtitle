"use strict";
const S = { source: null, cues: [], unsplit: null, unrefined: null, plain: null, media: null, track: null, mix: null, job: {}, voices: false, rev: 0, renderedRev: -1 };
const LANGS = { auto: "Tự nhận", zh: "Trung (giản thể)", "zh-hant": "Trung (phồn thể)", en: "Anh", ja: "Nhật", ko: "Hàn", th: "Thái", fr: "Pháp", de: "Đức", es: "Tây Ban Nha", ru: "Nga", vi: "Việt" };
const video = $("#video"), alt = $("#alt");
const clock = (ms) => { const s = ms / 1000; return `${s >= 3600 ? Math.floor(s / 3600) + ":" : ""}${String(Math.floor(s / 60) % 60).padStart(2, "0")}:${(s % 60).toFixed(1).padStart(4, "0")}`; };

// ── Job nền ──
async function runJob(box, start) {
  box = $(box);
  if (S.job[box.id]) throw new Error("Việc trước chưa xong, hãy đợi hoặc hủy.");
  S.job[box.id] = true;
  const bar = el("progress", { max: 1 }), text = el("span", { textContent: "Đang bắt đầu…" });
  let id = null, cancelled = false;
  const stop = el("button", { textContent: "Hủy", onclick() { cancelled = true; stop.disabled = true; text.textContent = "Đang hủy…"; if (id) api("POST", `/api/jobs/${id}/cancel`); } });
  box.replaceChildren(bar, text, stop); box.hidden = false;
  try {
    id = (await start((p) => { bar.value = p; text.textContent = `Đang tải lên ${Math.round(p * 100)}%`; })).job;
    if (cancelled) api("POST", `/api/jobs/${id}/cancel`);
    for (;;) {
      const j = await api("GET", `/api/jobs/${id}`);
      if (j.status === "done") return j.result;
      if (j.status === "error") throw new Error(j.error);
      if (j.status === "cancelled") return null;
      if (j.progress) bar.value = j.progress; else bar.removeAttribute("value");
      if (!cancelled) text.textContent = j.message || "Đang xử lý…";
      await new Promise((r) => setTimeout(r, 400));
    }
  } finally { S.job[box.id] = false; box.hidden = true; }
}
// Gắn hành động cho nút: khóa nút khi đang chạy, lỗi hiện ở khung thông báo.
function action(sel, box, fn) {
  const b = $(sel);
  b.onclick = async () => {
    b.disabled = true; note(box, "");
    try { await fn(); } catch (e) { note(box, e.message, "error"); }
    b.disabled = false; refresh();
  };
}
const post = (url, body) => () => api("POST", url, body);

// ── Tab ──
function openTab(tab) {
  $$("nav button").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === tab));
  $("#view-stt").hidden = tab !== "stt"; $("#view-translate").hidden = tab !== "translate"; $("#view-settings").hidden = tab !== "settings"; $("#view-media").hidden = tab !== "tts" && tab !== "mixer";
  $$(".tab-tts").forEach((x) => (x.hidden = tab !== "tts")); $$(".tab-mixer").forEach((x) => (x.hidden = tab !== "mixer"));
  if ($("#view-media").hidden) video.pause();
  // Rời tab Cài đặt là lưu, để tab khác luôn chạy với giá trị đang hiển thị.
  if (tab !== "settings" && settingsDirty) saveSettings().then(() => note("#banner", ""), (e) => note("#banner", `Chưa lưu được cài đặt. ${e.message}`, "error"));
  if ((tab === "tts" || tab === "mixer") && !S.voices) loadVoices();
  if (tab === "tts" || tab === "mixer") showSttVideo();
}
$$("nav button").forEach((b) => (b.onclick = () => openTab(b.dataset.tab)));

// ── Cấu hình dịch ──
const FIELDS = ["method", "google_chunk_size", "google_concurrent_lines", "google_delay_ms", "refine_prompt", "suggest_prompt", "base_url", "model", "temperature", "timeout", "batch_size", "translate_concurrency", "tts_workers", "tts_cores", "system_prompt", "source_lang", "target_lang"];
let defaults = {}, settingsDirty = false;
$("#view-settings").addEventListener("input", () => { settingsDirty = true; });
$("#go-settings").onclick = () => openTab("settings");
const OFFLINE = ["zh", "en"];
let offlineModels = [];
const isOffline = () => $("#set-method").value === "offline";
function showMethod() {
  const method = $("#set-method").value, off = method === "offline", from = $("#set-source_lang"), to = $("#set-target_lang");
  $("#method-quick").value = method;
  $$("[data-method]").forEach((x) => (x.hidden = !x.dataset.method.split(" ").includes(method)));
  for (const o of from.options) o.hidden = o.disabled = off && !OFFLINE.includes(o.value);
  to.disabled = off;
  if (off && to.value !== "vi") { to.value = "vi"; fillMaps(); }
  showOffline();
}
// Vừa chuyển sang AI Offline: ngôn ngữ đang chọn không dùng được thì đoán theo nội dung đã dán.
function pickMethod(value) {
  $("#set-method").value = value;
  const from = $("#set-source_lang"), text = $("#src-text").value;
  if (value === "offline" && !OFFLINE.includes(from.value)) from.value = !text.trim() || /[\u3400-\u9fff]/.test(text) ? "zh" : "en";
  showMethod();
}
$("#set-method").addEventListener("change", (e) => pickMethod(e.target.value));
$("#method-quick").onchange = (e) => { pickMethod(e.target.value); saveSettings().then(() => note("#translate-note", ""), (err) => note("#translate-note", err.message, "error")); };
$("#set-source_lang").onchange = () => showOffline();

const mb = (m) => `${Math.round(m.size / 1e6)} MB`;
function showOffline() {
  const m = offlineModels.find((x) => x.lang === $("#set-source_lang").value), busy = S.job["job-offline"] || S.job["job-offline-set"];
  $("#offline-model").textContent = !m ? "AI Offline chỉ dịch được từ Trung (giản thể) hoặc Anh. Hãy chọn lại ngôn ngữ hoặc cách dịch."
    : m.ready ? `Model ${m.name} đã có trên server.` : `Chưa có model ${m.name}. Server sẽ tải ${mb(m)}, chỉ một lần.`;
  $("#offline-download").hidden = !m || m.ready; $("#offline-download").disabled = busy;
  $("#offline-list").replaceChildren(...offlineModels.map((x) => el("div", { className: "row" },
    el("span", { className: "grow", textContent: `${LANGS[x.lang]} → Việt: ${x.name}, ${mb(x)}` }),
    x.ready ? el("span", { className: "muted", textContent: "Đã tải" }) : el("button", { textContent: "Tải model", disabled: busy, onclick: () => getOffline(x.lang, "#job-offline-set", "#settings-note") }))));
}
async function loadOffline() { offlineModels = (await api("GET", "/api/offline/models")).models; showOffline(); }
async function getOffline(lang, box, message) {
  note(message, "");
  try {
    const job = runJob(box, post("/api/offline/download", { lang }));
    showOffline(); await job;
  } catch (e) { note(message, e.message, "error"); }
  await loadOffline().catch((e) => note(message, e.message, "error"));
}
$("#offline-download").onclick = () => getOffline($("#set-source_lang").value, "#job-offline", "#translate-note");
function showSettings(s) {
  for (const f of FIELDS) $(`#set-${f}`).value = s[f] ?? "";
  settingsDirty = false; showMethod();
  $("#set-tts_workers").placeholder = `tự chọn (${s.tts_auto.workers})`; $("#set-tts_cores").placeholder = `tự chọn (${s.tts_auto.cores})`;
  $("#set-tts_cores").max = $("#set-tts_workers").max = s.cpus;
  $("#tts-plan").textContent = `Đang áp dụng: đọc ${s.tts_plan.workers} câu cùng lúc, tối đa ${s.tts_plan.cores}/${s.cpus} luồng CPU.`;
  $("#ai-info").textContent = s.method === "offline" ? "Dịch ngay trên máy chạy app, không gửi phụ đề ra ngoài." : s.method === "llm" ? `Dịch bằng AI, model: ${s.model || "mặc định của server"} · ${s.translate_concurrency} lượt gọi cùng lúc.` : "Dịch bằng Google miễn phí.";
  defaults = { system_prompt: s.default_prompt, refine_prompt: s.default_refine_prompt, suggest_prompt: s.default_suggest_prompt };
  $("#api-key").value = ""; $("#api-key").placeholder = s.has_key ? s.key_masked : "không bắt buộc với server local";
  $("#key-info").textContent = !s.has_key ? "Chưa có key" : s.key_source === "config" ? "Đang dùng key đã lưu. Nhập key mới để thay." : `Đang dùng key từ biến môi trường ${s.key_source}`;
  $("#clear-key").disabled = s.key_source !== "config";
}
async function saveSettings(extra = {}) {
  const bad = $$("#view-settings input").find((i) => !i.checkValidity());
  if (bad) throw new Error(`${bad.closest("label").firstChild.textContent.trim()}: ${bad.validationMessage}`);
  const body = Object.fromEntries(FIELDS.map((f) => { const i = $(`#set-${f}`); return [f, i.type === "number" ? i.valueAsNumber : i.value]; }));
  const key = $("#api-key").value.trim();
  showSettings(await api("PUT", "/api/settings", { ...body, ...(key ? { api_key: key } : {}), ...extra }));
}
action("#save-settings", "#settings-note", async () => { await saveSettings(); note("#settings-note", "Đã lưu. Áp dụng từ lần dịch hoặc tạo track kế tiếp."); });
action("#clear-key", "#llm-note", async () => { $("#api-key").value = ""; await saveSettings({ api_key: "" }); note("#llm-note", "Đã xóa key đã lưu."); });
action("#test-llm", "#llm-note", async () => {
  await saveSettings(); note("#llm-note", "Đang gọi thử…");
  const r = await api("POST", "/api/llm/test");
  note("#llm-note", `Kết nối được (${r.ms} ms). Model trả lời: ${r.reply || "(trống)"}`);
});
for (const [button, field, name] of [["reset-prompt", "system_prompt", "dịch"], ["reset-refine", "refine_prompt", "biên tập"], ["reset-suggest", "suggest_prompt", "gợi ý name"]])
  $(`#${button}`).onclick = () => { $(`#set-${field}`).value = defaults[field]; note("#prompt-note", `Đã đưa prompt ${name} về mặc định. Bấm Lưu cài đặt để giữ.`); settingsDirty = true; };

// ── Bộ name ──
const mapValue = () => $(".map-select").value;
const mapRef = () => { const [lang, ...d] = mapValue().split("/"); return d.length ? { lang, domain: d.join("/") } : null; };
function setMap(v) { $$(".map-select").forEach((s) => { s.value = v; if (s.selectedIndex < 0) s.value = ""; }); localStorage.map = mapValue(); }
let nameSets = {};
function fillMaps() {
  const lang = $("#set-target_lang").value, keep = mapValue() || localStorage.map || "";
  // Bộ của ngôn ngữ đích lên trước.
  const keys = Object.keys(nameSets).sort((a, b) => (b === lang) - (a === lang));
  $$(".map-select").forEach((s) => s.replaceChildren(new Option("Không dùng", ""), ...keys.flatMap((l) => nameSets[l].map((d) => new Option(`${l}/${d}`, `${l}/${d}`)))));
  setMap(keep);
}
$("#names").addEventListener("changed", (e) => { nameSets = e.detail; fillMaps(); });
$$(".map-select").forEach((s) => (s.onchange = () => setMap(s.value)));
$$(".open-names").forEach((b) => (b.onclick = () => { const m = mapRef(); Names.open(m?.lang || $("#set-target_lang").value, m?.domain).catch((e) => alert(e.message)); }));

// ── Dịch ──
const parseSrt = async (text) => (await api("POST", "/api/srt/parse", { text })).cues;
const dumpSrt = (cues) => api("POST", "/api/srt/dump", cues);
let baseName = "phu_de";
$("#src-file").onchange = async (e) => {
  const f = await readFile(e.target); if (!f) return;
  baseName = f.name.replace(/\.\w+$/, ""); $("#src-text").value = f.text; $("#src-info").textContent = f.name;
};
function translateNote(box, r) {
  if (!r.partial) return note(box, [`Đã dịch xong ${r.cues.length} câu, mốc thời gian giữ nguyên.`, ...r.notes].join("\n"), r.notes.length ? "warn" : "");
  const at = r.untranslated.slice(0, 20).map((i) => (r.source || S.source)[i]?.index).join(", ");
  note(box, `Đã dịch xong nhưng có dòng giữ nguyên bản gốc${at ? ` (câu ${at}${r.untranslated.length > 20 ? "…" : ""})` : ""}. Bấm Dịch lần nữa để dịch tiếp phần thiếu.\n${r.notes.join("\n")}`, "warn");
}
action("#translate", "#translate-note", async () => {
  const text = $("#src-text").value;
  if (!text.trim()) throw new Error("Chưa có nội dung để dịch.");
  await saveSettings();
  const r = await runJob("#job-translate", post("/api/translate", { text, map: mapRef(), use_cache: !$("#no-cache").checked })).finally(() => isOffline() && loadOffline().catch(() => {}));
  if (!r) return note("#translate-note", "Đã hủy. Phần đã dịch được giữ trong cache.");
  S.plain = r.plain !== null;
  outEdited = false;
  // Text thường chỉ có mốc thời gian giả, không đưa sang tab TTS.
  S.plainPairs = S.plain ? r.source.map((c, i) => [c.text, r.cues[i].text]) : null;
  S.plainSource = S.plain ? text : null;
  S.source = S.plain ? null : r.source;
  dropUnsplit(); dropUnrefined();
  setCues(S.plain ? [] : r.cues);
  $("#out-text").value = S.plain ? r.plain : await dumpSrt(r.cues);
  translateNote("#translate-note", r);
});
let outEdited = false;
$("#out-text").oninput = () => { outEdited = true; refresh(); };
// Bản dịch sửa ở tab Dịch phải được áp dụng trước khi dùng ở nơi khác.
async function applyOutput() {
  if (!outEdited || S.plain) return;
  const cues = await parseSrt($("#out-text").value);
  if (!cues.length) throw new Error("Bản dịch không phải định dạng .srt hợp lệ.");
  if (S.source && S.source.length !== cues.length) S.source = null;
  if (S.unrefined && !S.unsplit && S.unrefined.cues.length !== cues.length) dropUnrefined();
  // Khác mốc đầu hoặc cuối nghĩa là đã dán phụ đề khác vào, bản trước khi tách không còn liên quan.
  if (S.unsplit && (S.unsplit.cues[0].start !== cues[0].start || S.unsplit.cues.at(-1).end !== cues.at(-1).end)) dropUnsplit();
  if (S.unsplit) S.unsplit.edited = true;
  setCues(cues); outEdited = false;
}
action("#to-tts", "#translate-note", async () => {
  if (S.plain) throw new Error("Text thường không có mốc thời gian nên không ghép với video được. Hãy dịch file .srt.");
  await applyOutput(); openTab("tts");
});
$("#save-out").onclick = () => saveText(`${baseName}.${$("#set-target_lang").value}.${S.plain ? "txt" : "srt"}`, $("#out-text").value);
// Mở thẳng file đã dịch thì S.source trống; khi đó lấy bản gốc đang có ở ô Nội dung.
async function ensureSource() {
  const t = S.unsplit || S;
  if (t.source || S.plainPairs) return;
  const cues = await parseSrt($("#src-text").value);
  if (!cues.length) throw new Error("Cần phụ đề gốc để tìm tên. Mở file .srt gốc ở ô Nội dung rồi bấm lại.");
  if (cues.length !== t.cues.length) throw new Error(`Bản gốc có ${cues.length} câu, bản dịch có ${t.cues.length} câu nên không ghép được để tìm tên.`);
  t.source = cues; setCues(S.cues);
}
// Tách câu làm bản dịch hết khớp từng câu với bản gốc, nên giữ cả hai bản trước khi tách trong S.unsplit.
function dropUnsplit() { S.unsplit = null; note("#split-note", ""); }
const splitLimit = $("#split-limit");
splitLimit.value = localStorage.splitLimit || 42;
splitLimit.onchange = () => { if (splitLimit.checkValidity()) localStorage.splitLimit = splitLimit.value; };
action("#split", "#split-note", async () => {
  if (S.plain) throw new Error("Text thường không có mốc thời gian nên không tách được. Hãy dịch file .srt.");
  if (!splitLimit.checkValidity()) throw new Error("Số ký tự mỗi câu phải là số nguyên từ 10 đến 500.");
  await applyOutput();
  const before = S.cues, limit = splitLimit.valueAsNumber;
  const r = await api("POST", "/api/srt/split", { cues: before, limit });
  if (S.cues !== before || outEdited) throw new Error("Bản dịch vừa thay đổi trong lúc tách. Hãy bấm Tách câu lại.");
  const long = r.long ? `${r.long} câu vẫn dài hơn nhiều so với ${limit} ký tự vì không có chỗ cắt hoặc thời gian quá ngắn.` : "";
  if (!r.split) return note("#split-note", long || `Không có câu nào cần tách. Câu chỉ dài hơn ${limit} ký tự một chút mà không có dấu câu để ngắt thì được giữ nguyên.`, long ? "warn" : "");
  S.unsplit ||= { source: S.source, cues: before, edited: false };
  S.source = null;
  setCues(r.cues); $("#out-text").value = await dumpSrt(r.cues);
  const warn = [r.short && `${r.short} đoạn hiện dưới 0,7 giây, có thể không kịp đọc.`, long].filter(Boolean);
  note("#split-note", [`Đã tách ${r.split} câu: từ ${before.length} thành ${r.cues.length} câu. Muốn dịch lại nhanh ở tab TTS thì hoàn tác trước.`, ...warn].join("\n"), warn.length ? "warn" : "");
});
action("#unsplit", "#split-note", async () => {
  if ((S.unsplit.edited || outEdited) && !confirm("Bạn đã sửa bản dịch sau khi tách. Hoàn tác sẽ bỏ các chỗ sửa đó. Tiếp tục?")) return;
  const { source, cues } = S.unsplit;
  dropUnsplit(); outEdited = false; S.source = source;
  setCues(cues); $("#out-text").value = await dumpSrt(cues);
  note("#split-note", "Đã trở về bản trước khi tách.");
});
// AI sửa lại bản dịch. Bản trước đó nằm trong S.unrefined để hoàn tác; result dùng để biết người dùng đã sửa tay chưa.
function dropUnrefined() { S.unrefined = null; note("#refine-note", ""); }
const outState = () => (S.plain ? $("#out-text").value : JSON.stringify(S.cues.map((c) => [c.start, c.end, c.text])));
action("#refine", "#refine-note", async () => {
  if (S.unsplit) throw new Error("Phụ đề đã tách câu nên không còn khớp với bản gốc. Hãy bấm Hoàn tác tách, biên tập xong rồi tách lại.");
  await applyOutput();
  if (!S.plain) await ensureSource();
  await saveSettings();
  const plain = S.plain, source = S.source, cues = S.cues, text = $("#out-text").value, before = outState();
  const body = plain ? { source_text: S.plainSource, text } : { source, cues };
  const r = await runJob("#job-refine", post("/api/refine", { ...body, map: mapRef(), use_cache: !$("#no-cache").checked }));
  if (!r) return note("#refine-note", "Đã hủy, bản dịch chưa thay đổi. Phần đã biên tập được giữ trong cache, bấm lại để làm tiếp.");
  if (S.plain !== plain || S.source !== source || S.cues !== cues || (!plain && outEdited) || outState() !== before) throw new Error("Bản dịch vừa thay đổi trong lúc biên tập, nên bỏ kết quả này. Hãy bấm lại.");
  const changed = r.cues.filter((c, i) => c.text !== (plain ? S.plainPairs[i]?.[1] : cues[i].text)).length;
  const old = { cues, text, pairs: S.plainPairs };
  if (plain) { S.plainPairs = S.plainPairs.map(([a], i) => [a, r.cues[i].text]); $("#out-text").value = r.plain; outEdited = false; }
  else { setCues(r.cues); $("#out-text").value = await dumpSrt(r.cues); }
  S.unrefined = { ...old, result: outState() };
  const at = r.untranslated.slice(0, 20).map((i) => r.cues[i].index).join(", ");
  note("#refine-note", [`Đã biên tập xong, sửa ${changed}/${r.cues.length} câu. Mốc thời gian giữ nguyên.`,
    r.partial && `Câu ${at}${r.untranslated.length > 20 ? "…" : ""} giữ bản dịch cũ vì AI không trả lời được. Để làm tiếp phần thiếu, bấm Hoàn tác biên tập rồi biên tập lại.`, ...r.notes].filter(Boolean).join("\n"), r.partial ? "warn" : "");
});
action("#unrefine", "#refine-note", async () => {
  const { cues, text, pairs, result } = S.unrefined;
  if (((!S.plain && outEdited) || outState() !== result) && !confirm("Bạn đã sửa bản dịch sau khi biên tập. Hoàn tác sẽ bỏ các chỗ sửa đó. Tiếp tục?")) return;
  dropUnrefined(); outEdited = false;
  if (S.plain) { S.plainPairs = pairs; $("#out-text").value = text; }
  else { setCues(cues); $("#out-text").value = await dumpSrt(cues); }
  note("#refine-note", "Đã trở về bản trước khi biên tập.");
});
action("#suggest", "#suggest-note", async () => {
  note("#suggest-note", "");
  await applyOutput(); await ensureSource();
  await saveSettings();
  const pairs = (S.plainPairs || (S.unsplit || S).source.map((c, i) => [c.text, (S.unsplit || S).cues[i].text])).filter(([a, b]) => a && b);
  const r = await runJob("#job-suggest", post("/api/names-suggest", { pairs }));
  if (!r) return;
  if (!r.pairs.length) return note("#suggest-note", r.rejected ? `AI không trả về tên riêng nào dùng được (đã loại ${r.rejected} dòng là câu thoại, từ thường hoặc sai dạng). Nếu bạn đã sửa prompt gợi ý name, hãy thử khôi phục mặc định trong Cài đặt.` : "AI không tìm thấy tên riêng nào.", r.rejected ? "warn" : "");
  const m = mapRef();
  await Names.open(m?.lang || $("#set-target_lang").value, m?.domain, r.pairs);
});

// ── Danh sách câu ──
let rows = [], order = [];
function persist() {
  try { localStorage.cues = JSON.stringify({ source: S.source, cues: S.cues, unsplit: S.unsplit, baseName }); } catch { /* quá lớn: chỉ mất phần tự khôi phục */ }
}
function setCues(cues) {
  S.cues = cues; S.rev++;
  rows = cues.map((c, i) => {
    const text = el("textarea", { value: c.text, rows: 1, spellcheck: false, ariaLabel: `Nội dung câu ${c.index}`, oninput() { c.text = text.value; if (S.unsplit) S.unsplit.edited = true; S.rev++; syncOut(); refresh(); } });
    const src = S.source?.[i]?.text;
    const pick = el("input", { type: "checkbox", ariaLabel: `Chọn câu ${c.index}`, onchange: refresh });
    const row = el("div", { className: "cue" }, pick,
      el("button", { className: "time", textContent: clock(c.start), title: `Câu ${c.index}: tua tới đây`, onclick: () => seek(c.start / 1000) }), text,
      el("button", { className: "say", textContent: "Đọc", title: "Nghe thử câu này", onclick() { $("#sample").value = c.text; preview(false); } }));
    if (src && src !== c.text) row.append(el("small", { textContent: src }));
    Object.assign(row, { pick, text });
    return row;
  });
  order = cues.map((c, i) => i).sort((a, b) => cues[a].start - cues[b].start);
  $("#cues").replaceChildren(...rows);
  $("#cue-count").textContent = cues.length ? `(${cues.length} câu)` : "";
  persist(); refresh(); drawOverlay(true);
}
let outTimer;
function syncOut() { // sửa ở tab TTS thì tab Dịch và bản lưu cũng đổi theo
  clearTimeout(outTimer);
  outTimer = setTimeout(async () => { persist(); if (!S.plain && !outEdited) $("#out-text").value = await dumpSrt(S.cues); drawOverlay(true); }, 400);
}
async function openSrt(input) {
  const f = await readFile(input); if (!f) return null;
  const cues = await parseSrt(f.text);
  if (!cues.length) throw new Error(`${f.name} không có câu phụ đề nào đúng định dạng .srt.`);
  return { ...f, cues };
}
$("#cue-file").onchange = async (e) => {
  try {
    const f = await openSrt(e.target); if (!f) return;
    baseName = f.name.replace(/(\.vi)?\.srt$/i, ""); S.plain = false; S.plainPairs = S.plainSource = null; outEdited = false; dropUnsplit(); dropUnrefined();
    if (S.source?.length !== f.cues.length || S.source.some((c, i) => c.start !== f.cues[i].start)) S.source = null;
    setCues(f.cues); $("#out-text").value = await dumpSrt(f.cues); refresh();
  } catch (err) { note("#render-note", err.message, "error"); }
};
$("#source-file").onchange = async (e) => {
  try {
    const f = await openSrt(e.target); if (!f) return;
    if (S.cues.length && f.cues.length !== S.cues.length) throw new Error(`Bản gốc có ${f.cues.length} câu, bản dịch có ${S.cues.length} câu nên không ghép được.`);
    S.source = f.cues; dropUnsplit(); dropUnrefined(); setCues(S.cues.length ? S.cues : f.cues.map((c) => ({ ...c }))); note("#redo-note", `Đã nạp bản gốc ${f.name}.`);
  } catch (err) { note("#redo-note", err.message, "error"); }
};
$("#save-cues").onclick = async () => saveText(`${baseName}.vi.srt`, await dumpSrt(S.cues));

async function redo(only) {
  if (!S.source) throw new Error("Chưa có phụ đề gốc. Mở file .srt gốc để dịch lại.");
  const source = S.source, cues = S.cues;
  await saveSettings();
  const r = await runJob("#job-redo", post("/api/translate", { cues: source, only, map: mapRef(), use_cache: only === null }));
  if (!r) return note("#redo-note", "Đã hủy.");
  if (S.source !== source || S.cues !== cues) throw new Error("Phụ đề đã được thay bằng file khác trong lúc dịch, nên bỏ kết quả này.");
  r.positions.forEach((p, i) => (cues[p].text = r.cues[i].text));
  setCues(cues); syncOut(); translateNote("#redo-note", r);
}
action("#redo-all", "#redo-note", () => redo(null));
action("#redo-picked", "#redo-note", () => redo(rows.flatMap((r, i) => (r.pick.checked ? [i] : []))));

// ── Video, overlay, track ──
function cueAt(ms) {
  let hit = -1;
  for (const i of order) { if (S.cues[i].start > ms) break; if (ms < S.cues[i].end) hit = i; }
  return hit;
}
let current = -1;
function drawOverlay(force) {
  const i = cueAt((video.currentSrc && S.media ? video : alt).currentTime * 1000);
  if (i === current && !force) return;
  rows.forEach((r, n) => r.classList.toggle("now", n === i));
  if (i >= 0 && i !== current && !$("#cues").contains(document.activeElement)) {
    const box = $("#cues"), r = rows[i];
    box.scrollTop = r.offsetTop - box.offsetTop - box.clientHeight / 3;
  }
  current = i;
  $("#overlay").textContent = i >= 0 && $("#show-sub").checked ? S.cues[i].text.replace(/<[^>]+>|\{\\[^}]*\}/g, "") : "";
}
$("#show-sub").onchange = () => drawOverlay(true);
$("#fullscreen").onclick = () => {
  if (document.fullscreenElement) document.exitFullscreen();
  else if ($("#stage").requestFullscreen) $("#stage").requestFullscreen();
  else video.webkitEnterFullscreen?.(); // iPhone chỉ phóng to được video, không kèm phụ đề vẽ chồng
};
function seek(s) { if (S.media) video.currentTime = s; else if (S.track) alt.currentTime = s; }

const trackName = () => $("[name=track]:checked").value;
const trackOf = (name) => (name === "tts" ? S.track : name === "mix" ? S.mix : null);
// Track TTS/mix phát bằng thẻ audio riêng, bám theo đồng hồ của video.
function syncAudio(jump) {
  if (!S.media || trackName() === "live") return; // live.js tự lo phần tiếng
  const t = trackOf(trackName());
  video.muted = !!t;
  if (!t) return alt.pause();
  const at = video.currentTime - (t.start || 0);
  if (at < 0 || at >= (t.length ?? t.duration)) return alt.pause();
  if (jump || Math.abs(alt.currentTime - at) > 0.12) alt.currentTime = at;
  alt.playbackRate = video.playbackRate; alt.volume = video.volume;
  if (video.paused || video.seeking || video.readyState < 3) alt.pause();
  else if (alt.paused) alt.play().catch(() => {});
}
function selectTrack(name) {
  const t = trackOf(name);
  $(`[name=track][value=${name}]`).checked = true;
  alt.pause();
  if (name === "live") video.muted = false;
  Live.use(name === "live");
  if (t && !alt.src.endsWith(t.url)) alt.src = t.url;
  alt.toggleAttribute("controls", !S.media && !!t);
  syncAudio(true);
}
$$("[name=track]").forEach((r) => (r.onchange = () => selectTrack(r.value)));
for (const ev of ["play", "playing", "pause", "seeked", "ratechange", "volumechange", "waiting", "ended"]) video.addEventListener(ev, () => syncAudio(ev === "seeked"));
video.addEventListener("seeking", () => alt.pause());
setInterval(() => { if (!video.paused) syncAudio(false); }, 500);
(function tick() { drawOverlay(false); requestAnimationFrame(tick); })();

function useMedia(m) {
  if (!m) return;
  Live.stop();
  S.media = m; S.track = null; S.mix = null; $("#report").replaceChildren();
  alt.removeAttribute("src"); alt.load(); video.src = m.url; selectTrack("orig");
  if (baseName === "phu_de") baseName = m.name.replace(/\.\w+$/, "");
  const i = m.info;
  $("#video-info").textContent = `${m.name} · ${clock(i.duration * 1000)} · ${i.width}×${i.height}${i.acodec ? "" : " · không có tiếng"}${m.proxy ? " · đang xem bản chuyển đổi" : ""}`;
  refresh();
}
const mediaError = (e) => { $("#video-info").textContent = ""; alert(e.message); };
// Tải file lên, trả về job đăng ký file. query: tham số thêm cho API.
const upload = (f, query = "") => (progress) => new Promise((resolve, reject) => {
  const x = new XMLHttpRequest();
  x.open("POST", `/api/media/upload?name=${encodeURIComponent(f.name)}${query}`);
  x.upload.onprogress = (p) => progress(p.loaded / p.total);
  x.onload = () => { try { const d = JSON.parse(x.responseText); x.status === 200 ? resolve(d) : reject(new Error(d.detail)); } catch { reject(new Error(`Lỗi HTTP ${x.status}`)); } };
  x.onerror = () => reject(new Error("Tải file lên thất bại."));
  x.send(f);
});
$("#video-file").onchange = async (e) => {
  const f = e.target.files[0]; e.target.value = ""; if (!f) return;
  S.sttVideo = null;
  try { useMedia(await runJob("#job-media", upload(f))); } catch (err) { mediaError(err); }
};
async function openPath() {
  const path = $("#video-path").value; if (!path.trim()) return;
  S.sttVideo = null;
  try { useMedia(await runJob("#job-media", post("/api/media/open", { path }))); } catch (err) { mediaError(err); }
}
// Video đã chọn ở tab Nhận dạng: chỉ tạo bản xem trước khi thật sự mở tab cần đến nó.
async function showSttVideo() {
  const m = S.sttVideo; if (!m) return;
  S.sttVideo = null;
  try {
    const r = await runJob("#job-media", post(`/api/media/${m.id}/view`));
    if (r) useMedia(r); else S.sttVideo = m; // hủy: lần mở tab sau làm lại
  } catch (err) { mediaError(err); }
}
$("#video-open").onclick = openPath;
$("#video-path").onkeydown = (e) => { if (e.key === "Enter") openPath(); };

// ── TTS ──
const voiceBody = () => ({ model: $("#tts-model").value, voice: $("#voice").value, temperature: $("#tts-temp").valueAsNumber });
async function loadVoices() {
  S.voices = true;
  try {
    const model = $("#tts-model").value;
    const r = await runJob("#job-voice", post("/api/tts/voices", { model }));
    if (!r) { S.voices = false; return; }
    const keep = localStorage[`voice_${model}`] || r.default;
    $("#voice").replaceChildren(...r.voices.map((v) => new Option(v.label + (v.saved ? " (đã clone)" : ""), v.id)));
    if (r.voices.some((v) => v.id === keep)) $("#voice").value = keep;
  } catch (e) { S.voices = false; note("#render-note", e.message, "error"); }
  refresh();
}
$("#voices-refresh").onclick = loadVoices;
$("#voice").onchange = () => { localStorage[`voice_${$("#tts-model").value}`] = $("#voice").value; S.rev++; refresh(); };
$("#tts-model").onchange = () => { $("#temp-field").hidden = $("#tts-model").value !== "v3turbo"; $("#voice").replaceChildren(); S.rev++; loadVoices(); };
async function preview(force) {
  const player = $("#sample-audio");
  try {
    if (!$("#voice").value) throw new Error("Chưa có voice. Bấm Làm mới.");
    const r = await runJob("#job-voice", post("/api/tts/preview", { ...voiceBody(), text: $("#sample").value, force }));
    if (!r) return;
    video.pause(); player.hidden = false; player.src = r.url; player.play().catch(() => {});
    if (force) S.rev++;
    note("#render-note", "");
  } catch (e) { note("#render-note", e.message, "error"); }
  cacheInfo(); refresh();
}
$("#preview").onclick = () => preview(false);
$("#preview-force").onclick = () => preview(true);
const showCache = (c) => ($("#cache-info").textContent = `${c.files} câu, ${(c.bytes / 1e6).toFixed(1)} MB`);
const cacheInfo = async () => showCache(await api("GET", "/api/tts/preview-cache"));
$("#cache-clear").onclick = async () => showCache(await api("DELETE", "/api/tts/preview-cache"));

const FIT = {
  speed_push: "Dùng khoảng lặng trước câu kế, rồi tăng tốc đến mức tối đa. Vẫn thừa thì câu sau bị lùi.",
  speed_cut: "Như trên nhưng không lùi: phần còn thừa bị cắt, có thể mất chữ cuối câu.",
  push: "Giọng tự nhiên nhất, nhưng thoại dày sẽ lệch dần so với hình.",
  auto: "Mỗi câu tự nhanh vừa đủ để nằm trong khung thời gian của nó, tối đa 3x.",
};
$("#fit-mode").onchange = () => { const m = $("#fit-mode").value; $("#fit-help").textContent = FIT[m]; $("#speed-field").hidden = !m.startsWith("speed"); S.rev++; refresh(); };
const renderBody = () => ({ ...voiceBody(), cues: S.cues, media: S.media?.id ?? null, mode: $("#fit-mode").value, max_speed: $("#max-speed").valueAsNumber });
function showTrack(r, rev, media) {
  S.track = r; S.mix = null; S.renderedRev = rev;
  const bad = r.report.filter((p) => p.flags.length);
  note("#render-note", `Track dài ${r.duration.toFixed(3)} giây${media ? ", đúng bằng video" : ""}. ${bad.length ? `${bad.length} câu nên nghe lại:` : "Mọi câu đều vừa khung."}`);
  const say = (p) => [p.flags.includes("outside") && "nằm sau khi video kết thúc, không được đọc", p.speed > 1.3 && `nhanh ${p.speed.toFixed(2)}x`, p.shift > 0.05 && `lùi ${p.shift}s`, p.flags.includes("cut") && `cắt ${p.cut}s`].filter(Boolean).join(", ");
  $("#report").replaceChildren(...bad.map((p) => el("button", { textContent: `Câu ${S.cues[p.cue]?.index}: ${say(p)}`, onclick: () => seek(p.at) })));
  refresh();
}
action("#render", "#render-note", async () => {
  await applyOutput();
  if (!S.cues.length) throw new Error("Chưa có phụ đề.");
  if (!$("#voice").value) throw new Error("Chưa có voice. Bấm Làm mới.");
  const rev = S.rev, media = S.media;
  const r = await runJob("#job-render", post("/api/tts/render", renderBody()));
  if (!r) return note("#render-note", "Đã hủy. Các câu đã đọc được giữ lại cho lần sau.");
  if (S.media !== media) throw new Error("Video đã đổi trong lúc tạo track, hãy tạo lại.");
  showTrack(r, rev, media); selectTrack("tts");
});
const doneNote = (box, r) => { const b = $(box); note(b, `Đã xuất: ${r.path}\n`); b.append(el("a", { href: `${r.url}?download=1`, textContent: `Tải ${r.name}` })); };
action("#tts-export", "#export-note", async () => {
  const r = await runJob("#job-export", post("/api/tts/export", { track: S.track.track, format: $("#tts-format").value }));
  if (r) doneNote("#export-note", r);
});
$("#to-mixer").onclick = () => openTab("mixer");

// ── Mixer ──
const mixBody = (extra) => ({ track: S.track.track, media: S.media.id, ...Object.fromEntries($$("[data-mix]").map((i) => [i.dataset.mix, i.valueAsNumber])), strip_voice: $("#strip").checked, ...extra });
action("#mix-preview", "#mix-note", async () => {
  const track = S.track;
  const r = await runJob("#job-mix", post("/api/mix/preview", mixBody({ start: video.currentTime })));
  if (!r || S.track !== track) return;
  S.mix = r; refresh(); selectTrack("mix"); video.currentTime = r.start; video.play().catch(() => {});
  note("#mix-note", `Đang nghe bản mix từ ${clock(r.start * 1000)}, dài ${Math.round(r.length)} giây. Đổi thông số thì bấm nghe thử lại.`);
});
async function mixExport(extra) {
  const track = S.track;
  const r = await runJob("#job-mix", post("/api/mix/export", mixBody(extra)));
  if (!r) return note("#mix-note", "Đã hủy.");
  if (r.kind === "audio" && S.track === track) { S.mix = { url: r.url, start: 0, duration: track.duration }; refresh(); selectTrack("mix"); }
  doneNote("#mix-note", r);
}
action("#mix-audio", "#mix-note", () => mixExport({ kind: "audio", format: $("#mix-format").value }));
action("#mix-video", "#mix-note", () => mixExport({ kind: "video", cues: $("#mix-subs").checked ? S.cues : null }));

// ── Trạng thái nút ──
function refresh() {
  const out = $("#out-text").value.trim() !== "" || S.cues.length > 0;
  $("#to-tts").disabled = $("#save-out").disabled = !out; $("#suggest").disabled = !out || S.job["job-suggest"];
  $("#split").disabled = !out; $("#unsplit").hidden = !S.unsplit;
  $("#refine").disabled = !out || S.job["job-refine"]; $("#unrefine").hidden = !S.unrefined || !!S.unsplit; $("#unrefine").disabled = !!S.job["job-refine"];
  const n = rows.filter((r) => r.pick.checked).length, busyRedo = S.job["job-redo"];
  $("#redo-picked").textContent = `Dịch lại câu đã chọn (${n})`;
  $("#redo-picked").disabled = !n || !S.source || busyRedo; $("#redo-all").disabled = !S.source || busyRedo;
  $("#source-info").textContent = S.source ? "Dịch lại từ bản gốc bằng cách dịch đang chọn ở tab Dịch. Tích vào câu để chỉ dịch lại câu đó." : S.unsplit ? "Phụ đề đã tách câu nên không còn khớp với bản gốc. Bấm Hoàn tác tách ở tab Dịch rồi mới dịch lại được." : "Cần phụ đề gốc để dịch lại. Mở file .srt gốc có cùng số câu.";
  $("#tts-export").disabled = !S.track || S.job["job-export"]; $("#to-mixer").disabled = !S.track; $("#save-cues").disabled = !S.cues.length;
  $("[name=track][value=tts]").disabled = !S.track; $("[name=track][value=mix]").disabled = !S.mix;
  const ready = S.media && S.track;
  for (const id of ["mix-preview", "mix-audio", "mix-video"]) $("#" + id).disabled = !ready || S.job["job-mix"];
  const live = Live.session, busyLive = S.job["job-live"];
  $("#strip").disabled = !!S.media && !S.media.info.acodec;
  $("[name=track][value=live]").disabled = !live;
  $("#live").textContent = live ? "Dừng lồng tiếng" : busyLive ? "Đang dừng…" : "Xem và lồng tiếng ngay";
  $("#live").disabled = !live && (!S.media || !S.cues.length || !$("#voice").value || busyLive || S.job["job-render"]);
  if (!S.job["job-render"]) $("#render").disabled = !!busyLive;
  note("#live-need", live ? (live.rev !== S.rev ? "Phụ đề hoặc giọng đọc đã đổi. Dừng rồi bấm xem lại để nghe bản mới, câu không đổi sẽ không phải đọc lại." : "")
    : !S.media ? "Hãy chọn video." : !S.cues.length ? "Chưa có phụ đề tiếng Việt." : !$("#voice").value ? (S.job["job-voice"] ? "Đang nạp danh sách giọng đọc…" : "Chưa có giọng đọc. Chọn ở tab 3.") : S.job["job-render"] ? "Đang tạo track ở tab 3." : "", live ? "warn" : "");
  const stale = S.track && S.renderedRev !== S.rev;
  note("#mix-need", !S.media ? "Hãy chọn video." : !S.track ? "Hãy tạo track TTS ở tab 3, hoặc bấm Xem và lồng tiếng ngay." : stale ? "Phụ đề hoặc giọng đọc đã đổi sau khi tạo track. Tạo lại track ở tab 3 để cập nhật." : S.media.info.acodec ? "" : "Video không có tiếng, bản mix chỉ gồm giọng TTS.", stale ? "warn" : "");
  $("#render").textContent = stale ? "Tạo lại track TTS (phụ đề hoặc giọng đã đổi)" : "Tạo track TTS";
}
$$("input[type=range]").forEach((i) => { const show = () => (i.nextElementSibling.textContent = i.value); i.addEventListener("input", show); show(); });
for (const id of ["#tts-temp", "#max-speed"]) $(id).addEventListener("change", () => { S.rev++; refresh(); });

// stt.js nạp sau file này nên đợi mọi script chạy xong.
addEventListener("DOMContentLoaded", async function init() {
  $("#set-source_lang").replaceChildren(...Object.entries(LANGS).map(([k, v]) => new Option(v, k)));
  $("#set-target_lang").replaceChildren(...Object.entries(LANGS).filter(([k]) => k !== "auto").map(([k, v]) => new Option(v, k)));
  $("#set-target_lang").onchange = fillMaps;
  $("#fit-mode").onchange();
  try {
    await Stt.init().catch((e) => note("#stt-note", e.message, "error"));
    showSettings(await api("GET", "/api/settings"));
    await loadOffline();
    await Names.reload();
    const s = await api("GET", "/api/state");
    const problems = [!s.models.v3turbo && "Model TTS v3 Turbo chưa tải. Chạy bash setup.sh, hoặc app sẽ tự tải khi mở tab TTS."].filter(Boolean);
    note("#banner", problems.join("\n"), "warn");
    cacheInfo();
  } catch (e) { note("#banner", e.message, "error"); }
  try {
    const saved = JSON.parse(localStorage.cues || "null");
    if (saved?.cues?.length) { S.source = saved.source; S.unsplit = saved.unsplit || null; baseName = saved.baseName; S.plain = false; setCues(saved.cues); $("#out-text").value = await dumpSrt(saved.cues); const source = S.source || S.unsplit?.source; if (source) $("#src-text").value = await dumpSrt(source); }
  } catch { /* bản lưu hỏng: bắt đầu trống */ }
  refresh();
});
