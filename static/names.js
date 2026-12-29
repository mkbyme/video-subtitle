"use strict";
// Tiện ích chung và màn hình Quản lý name.
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
function el(tag, props = {}, ...kids) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...kids);
  return node;
}
async function api(method, url, body) {
  let res;
  try {
    res = await fetch(url, { method, headers: body === undefined ? {} : { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch { throw new Error("Không kết nối được tới app. Kiểm tra cửa sổ đang chạy run.sh."); }
  const data = (res.headers.get("content-type") || "").includes("json") ? await res.json() : await res.text();
  if (!res.ok) {
    const d = data.detail;
    throw new Error(Array.isArray(d) ? d.map((x) => `${x.loc.slice(1).join(".")}: ${x.msg}`).join("\n") : d || `Lỗi HTTP ${res.status}`);
  }
  return data;
}
function note(box, text, kind = "") {
  box = typeof box === "string" ? $(box) : box;
  box.hidden = !text; box.textContent = text || ""; box.className = `notice ${kind}`;
}
function saveText(name, text) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
  el("a", { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}
async function readFile(input) {
  const file = input.files[0];
  input.value = "";
  if (!file) return null;
  const buf = await file.arrayBuffer();
  const head = new Uint8Array(buf.slice(0, 2));
  let text;
  if (head[0] === 0xff && head[1] === 0xfe) text = new TextDecoder("utf-16le").decode(buf);
  else if (head[0] === 0xfe && head[1] === 0xff) text = new TextDecoder("utf-16be").decode(buf);
  else {
    try { text = new TextDecoder("utf-8", { fatal: true }).decode(buf); }
    catch { text = new TextDecoder("gb18030").decode(buf); } // phụ đề tiếng Trung cũ
  }
  return { name: file.name, text };
}

const Names = (() => {
  const dlg = $("#names"), tbody = $("#nm-table tbody");
  let all = {}, lang = "vi", domain = "", dirty = false, suggestions = [], askDone = null;
  // Mỗi dòng: {raw} cho ghi chú/dòng trống, {k, v, raw} cho cặp tên. raw chỉ đổi khi dòng bị sửa.
  let lines = [];

  const parse = (text) => text.trim() === "" ? [] : text.replace(/^\ufeff/, "").trimEnd().split(/\r?\n/).map((raw) => {
    const s = raw.trim();
    if (!s || s.startsWith("#")) return { raw };
    const i = s.indexOf("=");
    return i < 0 ? { raw, k: s, v: "" } : { raw, k: s.slice(0, i).trim(), v: s.slice(i + 1).trim() };
  });
  const isPair = (l) => l.k !== undefined;
  const blank = (l) => isPair(l) && !l.k && !l.v; // dòng mới thêm chưa nhập gì
  const toText = () => lines.filter((l) => !blank(l)).map((l) => l.raw).join("\n").replace(/\n+$/, "") + (lines.length ? "\n" : "");
  const textMode = () => $("[name=nm-mode]:checked").value === "text";
  const pull = () => { if (textMode()) lines = parse($("#nm-text").value); };

  function issues() {
    const seen = new Map(), out = [];
    lines.filter((l) => !blank(l)).forEach((l, i) => {
      l.bad = "";
      if (!isPair(l)) return;
      if (!l.k) l.bad = "tên gốc trống";
      else if (/=/.test(l.k) || l.k.startsWith("#")) l.bad = "tên gốc không được chứa dấu = hoặc bắt đầu bằng #";
      else if (!l.v) l.bad = `“${l.k}” chưa có tên dịch`;
      else if (seen.has(l.k)) l.bad = `“${l.k}” trùng với dòng ${seen.get(l.k)}`;
      else seen.set(l.k, i + 1);
      if (l.bad) out.push(`Dòng ${i + 1}: ${l.bad}`);
    });
    return out;
  }
  function status() {
    const bad = issues();
    note("#nm-issues", bad.join("\n"), "warn");
    const n = lines.filter((l) => isPair(l) && !blank(l)).length;
    $("#nm-status").textContent = domain ? `${n} tên trong ${lang}/${domain}${dirty ? " · chưa lưu" : ""}` : "Chưa có bộ nào, bấm Tạo mới";
    $("#nm-save").disabled = !domain || !dirty || bad.length > 0;
    for (const id of ["nm-copy", "nm-rename", "nm-delete", "nm-download", "nm-add"]) $("#" + id).disabled = !domain;
    $("#nm-file").disabled = $("#nm-text").disabled = !domain;
    for (const tr of tbody.rows) $$("input", tr).forEach((i) => i.classList.toggle("bad", !!tr.line.bad));
  }
  const touch = () => { dirty = true; status(); };

  function rowFor(line) {
    const input = (field, label) => el("input", { value: line[field], ariaLabel: label, spellcheck: false, oninput(e) {
      line[field] = e.target.value.trim(); line.raw = `${line.k}=${line.v}`; touch();
    } });
    const tr = el("tr", {}, el("td", {}, input("k", "Tên gốc")), el("td", {}, input("v", "Tên dịch")),
      el("td", {}, el("button", { textContent: "Xóa", onclick() { lines.splice(lines.indexOf(line), 1); tr.remove(); touch(); } })));
    tr.line = line;
    return tr;
  }
  function filter() {
    const q = $("#nm-search").value.trim().toLowerCase();
    for (const tr of tbody.rows) tr.hidden = !!q && !`${tr.line.k}\n${tr.line.v}`.toLowerCase().includes(q);
  }
  function draw() {
    const text = textMode();
    $("#nm-table").hidden = text; $("#nm-text").hidden = !text; $("#nm-search").disabled = text;
    if (text) $("#nm-text").value = toText();
    else { tbody.replaceChildren(...lines.filter(isPair).map(rowFor)); filter(); }
    status();
  }
  function fillSelect(select, values, value) {
    select.replaceChildren(...values.map((v) => new Option(v, v)));
    if (values.includes(value)) select.value = value;
  }
  async function reload() {
    all = await api("GET", "/api/names");
    dlg.dispatchEvent(new CustomEvent("changed", { detail: all }));
  }
  async function show(newLang, newDomain) {
    lang = newLang;
    const list = all[lang] || [];
    domain = list.includes(newDomain) ? newDomain : list[0] || "";
    fillSelect($("#nm-lang"), [...new Set([...Object.keys(all), "vi", "en", lang])].sort(), lang);
    fillSelect($("#nm-domain"), list, domain);
    lines = domain ? parse((await api("GET", url())).text) : [];
    dirty = false;
    drawSuggestions(); draw();
  }
  const url = (d = domain) => `/api/names/${encodeURIComponent(lang)}/${encodeURIComponent(d)}`;
  const leave = () => !dirty || confirm(`Bộ ${lang}/${domain} có thay đổi chưa lưu. Bỏ các thay đổi này?`);
  const guard = (fn) => async (...a) => { try { await fn(...a); } catch (e) { note("#nm-issues", e.message, "error"); } };

  function ask(label, value) {
    askDone?.(null);
    const form = $("#nm-ask"), input = $("input", form);
    $("span", form).textContent = label; input.value = value; form.hidden = false; input.focus(); input.select();
    return new Promise((resolve) => { askDone = (v) => { form.hidden = true; askDone = null; resolve(v); }; });
  }
  $("#nm-ask").onsubmit = (e) => {
    e.preventDefault();
    const v = $("input", e.target).value.trim();
    if (!/^[\p{L}\p{N}\p{M}_][\p{L}\p{N}\p{M}_\- ]*$/u.test(v)) return note("#nm-issues", "Tên bộ chỉ gồm chữ, số, dấu cách, _ và -", "error");
    note("#nm-issues", ""); askDone?.(v);
  };
  $("#nm-ask button[type=button]").onclick = () => askDone?.(null);

  $("#nm-lang").onchange = guard(async (e) => { const v = e.target.value; if (leave()) await show(v); else e.target.value = lang; });
  $("#nm-domain").onchange = guard(async (e) => { const v = e.target.value; if (leave()) await show(lang, v); else e.target.value = domain; });
  async function create(label, value, text) {
    const name = await ask(label, value);
    if (!name) return;
    await api("PUT", url(name), { text, create: true });
    await reload(); await show(lang, name);
  }
  $("#nm-new").onclick = guard(async () => { if (leave()) await create(`Tên bộ mới (${lang}):`, "", ""); });
  $("#nm-copy").onclick = guard(async () => {
    pull(); status();
    if (issues().length) return;
    await create("Tên bản sao:", `${domain}_2`, toText());
  });
  $("#nm-rename").onclick = guard(async () => {
    if (dirty) throw new Error("Hãy lưu thay đổi trước khi đổi tên.");
    const name = await ask("Tên mới:", domain);
    if (!name || name === domain) return;
    await api("POST", url() + "/rename", { name });
    await reload(); await show(lang, name);
  });
  $("#nm-delete").onclick = guard(async () => {
    if (!confirm(`Xóa hẳn bộ ${lang}/${domain}? Không khôi phục được.`)) return;
    await api("DELETE", url()); dirty = false;
    await reload(); await show(lang);
  });
  $("#nm-save").onclick = guard(async () => {
    pull();
    lines = parse((await api("PUT", url(), { text: toText() })).text);
    dirty = false;
    await reload(); draw();
    $("#nm-status").textContent += " · đã lưu";
  });
  $$("[name=nm-mode]").forEach((r) => (r.onchange = () => {
    if (!textMode()) lines = parse($("#nm-text").value); // vừa rời dạng text
    draw();
  }));
  $("#nm-text").oninput = () => { pull(); touch(); };
  $("#nm-search").oninput = filter;
  $("#nm-add").onclick = () => {
    const line = { k: "", v: "", raw: "=" };
    lines.push(line);
    const tr = rowFor(line); tbody.append(tr); $("input", tr).focus(); status();
  };
  tbody.onkeydown = (e) => { if (e.key === "Enter") $("#nm-add").click(); };

  function merge(pairs) {
    for (const { k, v } of pairs) {
      const old = lines.find((l) => l.k === k);
      if (old) Object.assign(old, { v, raw: `${k}=${v}` });
      else lines.push({ k, v, raw: `${k}=${v}` });
    }
  }
  $("#nm-file").onchange = guard(async (e) => {
    const file = await readFile(e.target);
    if (!file) return;
    pull();
    const got = parse(file.text);
    if ($("#nm-import-mode").value === "replace") lines = got;
    else { const ok = got.filter((l) => isPair(l) && l.k && l.v); merge(ok); lines.push(...got.filter((l) => isPair(l) && !(l.k && l.v))); }
    dirty = true; draw();
  });
  $("#nm-download").onclick = () => { pull(); saveText(`${domain}.txt`, toText()); };

  function drawSuggestions() {
    const box = $("#nm-suggest");
    const have = new Map(lines.filter(isPair).map((l) => [l.k, l.v]));
    const fresh = suggestions.filter((s) => have.get(s.key) !== s.value);
    box.hidden = !suggestions.length;
    if (!suggestions.length) return;
    if (!fresh.length) {
      box.replaceChildren(el("p", { textContent: "Mọi tên AI tìm thấy đều đã có trong bộ này." }));
      return;
    }
    const rows = fresh.map((s) => {
      const old = have.get(s.key);
      const pick = el("input", { type: "checkbox", checked: old === undefined, ariaLabel: `Chọn ${s.key}` });
      const value = el("input", { value: s.value, ariaLabel: `Tên dịch của ${s.key}` });
      const tr = el("tr", {}, el("td", {}, pick), el("td", { textContent: s.key }), el("td", {}, value),
        el("td", { className: "muted", textContent: old === undefined ? "mới" : `đang là “${old}”` }));
      tr.get = () => pick.checked && value.value.trim() ? { k: s.key, v: value.value.trim() } : null;
      return tr;
    });
    box.replaceChildren(
      el("div", { className: "row" }, el("b", { className: "grow", textContent: `AI tìm thấy ${fresh.length} tên. Sửa, chọn rồi thêm vào bộ ${domain ? `${lang}/${domain}` : "(hãy tạo bộ trước)"}` }),
        el("button", { textContent: "Thêm mục đã chọn", className: "primary", disabled: !domain, onclick() {
          pull(); merge(rows.map((r) => r.get()).filter(Boolean)); suggestions = []; box.hidden = true; dirty = true; draw();
        } }),
        el("button", { textContent: "Bỏ qua", onclick() { suggestions = []; box.hidden = true; } })),
      el("table", {}, el("tbody", {}, ...rows)));
  }
  const close = () => { if (leave()) { dirty = false; suggestions = []; askDone?.(null); dlg.close(); } };
  $("#nm-close").onclick = close;
  dlg.oncancel = (e) => { e.preventDefault(); close(); };
  addEventListener("beforeunload", (e) => { if (dirty) e.preventDefault(); });

  return {
    reload,
    async open(l, d, found = []) {
      suggestions = found;
      await reload();
      if (!dlg.open) dlg.showModal();
      await show(l || "vi", d);
    },
  };
})();
