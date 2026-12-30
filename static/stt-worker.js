"use strict";
// Chạy TinyASR (WebAssembly, một luồng) trong trình duyệt. Nhận {audio, model, vad, wasm: [relaxed, thường], lang, duration};
// gửi {progress, message} rồi {words} hoặc {error}. Cùng cách gọi với _Engine trong videosub/stt.py.
const HEADER = 44, RATE = 16000, BLOCK = 5 * RATE * 2; // byte; audio là WAV mono 16-bit do stt.extract tạo
async function get(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`không lấy được ${url.split("?")[0]} (HTTP ${r.status})`);
  return r;
}
const gunzip = async (url) => new Uint8Array(await new Response((await get(url)).body.pipeThrough(new DecompressionStream("gzip"))).arrayBuffer());
async function compile([relaxed, plain]) {
  try { return await WebAssembly.compile(await (await get(relaxed)).arrayBuffer()); }
  catch { return WebAssembly.compile(await (await get(plain)).arrayBuffer()); } // trình duyệt chưa có relaxed SIMD
}

async function run({ audio, model, vad, wasm, lang, duration }) {
  const [module, ...files] = await Promise.all([compile(wasm), gunzip(model), gunzip(vad)]);
  const x = (await WebAssembly.instantiate(module, { env: { now: () => performance.now() / 1000 } })).exports;
  const mem = () => new Uint8Array(x.memory.buffer); // bộ nhớ có thể lớn thêm sau mỗi lần gọi
  const put = (b) => { const p = x.tinyasr_alloc(b.length); mem().set(b, p); return [p, b.length]; };
  const str = (p) => { const m = mem(); return new TextDecoder().decode(m.subarray(p, m.indexOf(0, p))); };

  const [a, v] = files.map(put), err = x.tinyasr_alloc(512);
  mem()[err] = 0;
  const models = x.tinyasr_load(...a, ...v, err, 512);
  if (!models) throw new Error(str(err));
  x.tinyasr_dealloc(...a); x.tinyasr_dealloc(...v);
  const file = x.tinyasr_file_new(models, put(new TextEncoder().encode(`${lang}\0`))[0], 0, err, 512);
  if (!file) throw new Error(str(err));

  const words = [];
  const drain = () => { for (let p; (p = x.tinyasr_file_next(file));) words.push(...JSON.parse(str(p))); };
  let done = 0;
  const push = (bytes) => {
    const n = bytes.length >> 1, pcm = new DataView(bytes.buffer, bytes.byteOffset, n * 2), p = x.tinyasr_alloc(n * 4);
    const out = new Float32Array(x.memory.buffer, p, n);
    for (let i = 0; i < n; i++) out[i] = pcm.getInt16(i * 2, true) / 32768;
    x.tinyasr_file_push(file, p, n); x.tinyasr_dealloc(p, n * 4);
    drain();
    done += n / RATE;
    postMessage({ progress: Math.min(1, done / duration), message: `Đang nhận dạng trong trình duyệt: ${Math.floor(done / 60)}/${Math.floor(duration / 60)} phút` });
  };

  // Đọc dần từng khúc để phim dài không chiếm RAM.
  const reader = (await get(audio)).body.getReader(), buf = new Uint8Array(BLOCK);
  let skip = HEADER, fill = 0;
  for (;;) {
    let { done: end, value } = await reader.read();
    if (end) break;
    const s = Math.min(skip, value.length); skip -= s; value = value.subarray(s);
    while (value.length) {
      const n = Math.min(value.length, BLOCK - fill);
      buf.set(value.subarray(0, n), fill); fill += n; value = value.subarray(n);
      if (fill === BLOCK) { push(buf); fill = 0; }
    }
  }
  if (fill > 1) push(buf.subarray(0, fill));
  x.tinyasr_file_finish(file); drain();
  return words;
}
onmessage = ({ data }) => run(data).then((words) => postMessage({ words }), (e) => postMessage({ error: String(e?.message || e) }));
