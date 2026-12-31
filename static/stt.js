"use strict";
// Tab Nhận dạng: chọn file, chọn ngôn ngữ, chạy TinyASR trong trình duyệt (stt-worker.js) hoặc trên server.
const Stt = (() => {
  let media = null, langs = [], busy = false, name = "phu_de";
  const lang = () => langs.find((l) => l.code === $("#stt-lang").value);
  const onServer = () => $("#stt-server").checked;

  function show() {
    const l = lang(), has = $("#stt-text").value.trim() !== "";
    $("#stt-model").textContent = !l ? "" : l.ready ? "Model đã có trên server, không cần tải lại." : `Chưa có model. Server sẽ tải ${Math.round(l.size / 1e6)} MB, chỉ một lần.`;
    $("#stt-download").hidden = !l || l.ready; $("#stt-download").disabled = busy;
    $("#stt-where").textContent = onServer() ? "Máy chạy app sẽ nhận dạng. Đóng tab này thì kết quả bị mất."
      : "Trình duyệt này sẽ nhận dạng; server chỉ tách âm thanh. Hãy giữ tab mở đến khi xong.";
    $("#stt-run").disabled = busy || !media || !l;
    $("#stt-to-translate").disabled = $("#stt-save").disabled = !has;
  }
  function persist() {
    try { localStorage.stt = JSON.stringify({ text: $("#stt-text").value, name, lang: $("#stt-lang").value, server: onServer() }); } catch { /* quá lớn: chỉ mất phần tự khôi phục */ }
  }
  async function loadModels() {
    const keep = $("#stt-lang").value;
    langs = (await api("GET", "/api/stt/models")).langs;
    $("#stt-lang").replaceChildren(...langs.map((l) => new Option(`${l.name}${l.ready ? " · đã có model" : ""}`, l.code)));
    if (keep) $("#stt-lang").value = keep;
  }

  function use(m) {
    if (!m) return;
    media = m; name = m.name.replace(/\.\w+$/, "");
    S.sttVideo = m.info.vcodec ? m : null;
    $("#stt-info").textContent = `${m.name} · ${clock(m.info.duration * 1000)}${m.info.vcodec ? "" : " · chỉ có tiếng"}`;
    note("#stt-note", m.info.acodec ? "" : "File này không có tiếng nên không nhận dạng được.", "error");
    show();
  }
  async function pick(start) {
    try { use(await runJob("#job-stt-media", start)); } catch (e) { note("#stt-note", e.message, "error"); }
  }
  $("#stt-file").onchange = (e) => { const f = e.target.files[0]; e.target.value = ""; if (f) pick(upload(f, "&stt=true")); };
  const open = () => { const path = $("#stt-path").value; if (path.trim()) pick(post("/api/media/open", { path, stt: true })); };
  $("#stt-open").onclick = open;
  $("#stt-path").onkeydown = (e) => { if (e.key === "Enter") open(); };

  // Chạy worker, trả về danh sách từ; null nếu người dùng hủy.
  function inBrowser(files, code) {
    const box = $("#job-stt"), bar = el("progress", { max: 1 }), text = el("span", { textContent: "Đang nạp model vào trình duyệt…" });
    const worker = new Worker("stt-worker.js");
    return new Promise((resolve, reject) => {
      box.replaceChildren(bar, text, el("button", { textContent: "Hủy", onclick: () => resolve(null) })); box.hidden = false;
      worker.onerror = (e) => { e.preventDefault(); reject(new Error(`Trình duyệt không chạy được bộ nhận dạng (${e.message || "lỗi worker"}). Hãy tích "Xử lý trên server".`)); };
      worker.onmessage = ({ data: d }) => {
        if (d.error) reject(new Error(`Nhận dạng trong trình duyệt bị lỗi: ${d.error}\nThử tích "Xử lý trên server".`));
        else if (d.words) resolve(d.words);
        else { bar.value = d.progress; text.textContent = d.message; }
      };
      worker.postMessage({ ...files, lang: code, duration: media.info.duration });
    }).finally(() => { worker.terminate(); box.hidden = true; });
  }

  async function guarded(fn) {
    busy = true; note("#stt-note", ""); show();
    try { await fn(); } catch (e) { note("#stt-note", e.message, "error"); }
    busy = false;
    await loadModels().catch(() => {});
    show();
  }
  $("#stt-download").onclick = () => guarded(async () => {
    if (await runJob("#job-stt", post("/api/stt/download", { lang: lang().code })) === null && !await isReady()) note("#stt-note", "Đã hủy tải model.");
  });
  // Job tải xong và job bị hủy đều trả về null, nên hỏi lại server.
  async function isReady() { const code = lang().code; await loadModels(); return langs.find((l) => l.code === code).ready; }

  $("#stt-run").onclick = () => guarded(async () => {
    const code = lang().code, source = media, body = { media: media.id, lang: code }, t = performance.now();
    let r;
    if (onServer()) r = await runJob("#job-stt", post("/api/stt/transcribe", body));
    else {
      const files = await runJob("#job-stt", post("/api/stt/prepare", body));
      const words = files && await inBrowser(files, code);
      r = words && await api("POST", "/api/stt/cues", words);
    }
    if (!r) return note("#stt-note", "Đã hủy.");
    if (!r.cues.length) return note("#stt-note", "Không nghe thấy lời nói nào. Kiểm tra lại ngôn ngữ đã chọn.", "warn");
    $("#stt-text").value = await dumpSrt(r.cues);
    name = source.name.replace(/\.\w+$/, "");
    persist();
    note("#stt-note", `Đã nhận dạng ${r.cues.length} câu trong ${Math.round((performance.now() - t) / 1000)} giây. Xem lại rồi bấm Chuyển sang Dịch.`);
  });

  $("#stt-to-translate").onclick = async () => {
    const text = $("#stt-text").value;
    try { if (!(await parseSrt(text)).length) throw new Error("Nội dung không còn đúng định dạng .srt."); }
    catch (e) { return note("#stt-note", e.message, "error"); }
    $("#src-text").value = text; $("#src-info").textContent = `${name} (từ tab Nhận dạng)`; baseName = name;
    if (lang() && $("#set-source_lang").value !== lang().translate) { $("#set-source_lang").value = lang().translate; showOffline(); }
    openTab("translate");
  };
  $("#stt-save").onclick = () => saveText(`${name}.${lang()?.translate || "goc"}.srt`, $("#stt-text").value);
  $("#stt-text").oninput = () => { persist(); show(); };
  $("#stt-lang").onchange = $("#stt-server").onchange = () => { persist(); show(); };

  return {
    // Gọi trước khi nạp cài đặt, để ngôn ngữ nguồn đã lưu có mặt trong danh sách ở tab Dịch.
    async init() {
      let saved = {};
      try { saved = JSON.parse(localStorage.stt || "{}"); } catch { /* bản lưu hỏng */ }
      await loadModels();
      const known = new Set(Object.keys(LANGS));
      for (const l of langs) if (!known.has(l.translate)) { known.add(l.translate); $("#set-source_lang").append(new Option(l.name.replace(/ \(.*/, ""), l.translate)); }
      if (langs.some((l) => l.code === saved.lang)) $("#stt-lang").value = saved.lang;
      $("#stt-server").checked = !!saved.server; $("#stt-text").value = saved.text || ""; name = saved.name || name;
      show();
    },
  };
})();
