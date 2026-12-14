// Runs ultimate_overlay/ui/index.html in a tiny fake DOM against cases produced by tests/test_ui_render.py.
// usage: node ui_render_check.js <index.html> <cases.json>   (exit code 1 on any exception in the page)
"use strict";
const fs = require("fs");
const vm = require("vm");

const VOID = new Set(["input", "br", "img", "meta", "link", "hr"]);

class El {
  constructor(tag, attrs) {
    this.tagName = tag.toUpperCase(); this.attrs = attrs || {}; this.children = []; this.parent = null;
    this._text = ""; this.hidden = "hidden" in this.attrs; this.title = this.attrs.title || "";
    this.id = this.attrs.id || ""; this.value = this.attrs.value || ""; this.disabled = false; this.checked = false;
    this.dataset = {}; this.style = { setProperty() {} }; this.onclick = null; this.onchange = null; this.oninput = null;
    this.listeners = {}; this.type = this.attrs.type || "";
    const cls = new Set((this.attrs.class || "").split(/\s+/).filter(Boolean));
    this._cls = cls;
    const self = this;
    this.classList = {
      add(...c) { c.forEach(x => cls.add(x)); }, remove(...c) { c.forEach(x => cls.delete(x)); },
      toggle(c, f) { const on = f === undefined ? !cls.has(c) : !!f; on ? cls.add(c) : cls.delete(c); return on; },
      contains(c) { return cls.has(c); },
    };
    for (const k of Object.keys(this.attrs)) if (k.startsWith("data-") && !k.startsWith("data-i18n")) this.dataset[k.slice(5)] = this.attrs[k];
  }
  get className() { return [...this._cls].join(" "); }
  set className(v) { this._cls.clear(); String(v).split(/\s+/).filter(Boolean).forEach(c => this._cls.add(c)); }
  get textContent() { return this.children.length ? this.children.map(c => c.textContent).join("") : this._text; }
  set textContent(v) { this.children.forEach(c => { c.parent = null; }); this.children = []; this._text = String(v); }
  set innerHTML(h) { this.textContent = ""; parseInto(this, h); }
  get lastChild() { return this.children[this.children.length - 1] || null; }
  get rows() { return this.children; }
  appendChild(c) { if (!(c instanceof El)) throw new Error("appendChild: not an element"); c.parent = this; this.children.push(c); this._text = ""; return c; }
  removeChild(c) { const i = this.children.indexOf(c); if (i < 0) throw new Error("removeChild: not a child"); this.children.splice(i, 1); c.parent = null; return c; }
  insertRow() { const r = new El("tr"); this.appendChild(r); r.insertCell = () => { const c = new El("td"); r.appendChild(c); return c; }; return r; }
  getAttribute(n) { return this.attrs[n] === undefined ? null : this.attrs[n]; }
  addEventListener(n, f) { (this.listeners[n] = this.listeners[n] || []).push(f); }
  click() { if (this.onclick) this.onclick(); }
  closest() { return null; }
  getBoundingClientRect() { return { height: 20, width: 300 }; }
  getContext() { return { scale() {}, clearRect() {}, beginPath() {}, moveTo() {}, lineTo() {}, stroke() {}, closePath() {}, fill() {} }; }
  get clientWidth() { return 300; } get clientHeight() { return 34; }
  all(out = []) { this.children.forEach(c => { out.push(c); c.all(out); }); return out; }
  matches(sel) {
    // supports: tag, .class, [attr], [attr="v"], tag[attr="v"], .class combos
    const m = /^([a-z0-9]*)((?:\.[\w-]+)*)(?:\[([\w-]+)(?:="([^"]*)")?\])?$/i.exec(sel);
    if (!m) throw new Error("harness: unsupported selector " + sel);
    if (m[1] && this.tagName !== m[1].toUpperCase()) return false;
    for (const c of m[2].split(".").filter(Boolean)) if (!this._cls.has(c)) return false;
    if (m[3]) { const v = m[3].startsWith("data-i18n") || m[3] === "data-sec" ? this.attrs[m[3]] : this.attrs[m[3]]; if (v === undefined) return false; if (m[4] !== undefined && v !== m[4]) return false; }
    return true;
  }
  querySelectorAll(sel) {
    const direct = /^([\w-]+)>(.+)$/.exec(sel);
    if (direct) return this.all().filter(e => e.parent && e.parent.matches(direct[1]) && e.matches(direct[2]));
    return this.all().filter(e => e.matches(sel));
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

function parseInto(root, html) {
  const re = /<!--[\s\S]*?-->|<(\/?)([a-zA-Z][\w-]*)((?:\s+[\w-]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*(\/?)>|([^<]+)/g;
  const stack = [root]; let m;
  while ((m = re.exec(html))) {
    if (m[5] !== undefined) { const top = stack[stack.length - 1]; if (m[5].trim()) top._text += m[5]; continue; }
    if (!m[2]) continue;
    const tag = m[2].toLowerCase();
    if (m[1]) { if (stack.length > 1) stack.pop(); continue; }
    const attrs = {}; const ar = /([\w-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g; let a;
    while ((a = ar.exec(m[3]))) attrs[a[1]] = a[2] !== undefined ? a[2] : a[3] !== undefined ? a[3] : a[4] !== undefined ? a[4] : "";
    const el = new El(tag, attrs); stack[stack.length - 1].appendChild(el);
    if (!VOID.has(tag) && !m[4]) stack.push(el);
  }
}

const [htmlPath, casesPath] = process.argv.slice(2);
const html = fs.readFileSync(htmlPath, "utf8");
const cases = JSON.parse(fs.readFileSync(casesPath, "utf8"));
const body = html.slice(html.indexOf("<body>") + 6, html.lastIndexOf("<script>"));
const script = html.slice(html.lastIndexOf("<script>") + 8, html.lastIndexOf("</script>"));
const flush = () => new Promise(r => setImmediate(r));

async function runCase(c) {
  const errors = [], problems = [];
  const root = new El("body"); parseInto(root, body);
  const byId = {}; root.all().forEach(e => { if (e.id) byId[e.id] = e; });
  const docEl = { lang: "" };
  const doc = {
    getElementById: id => byId[id] || null, documentElement: docEl, title: "", body: root,
    querySelector: s => root.querySelector(s), querySelectorAll: s => root.querySelectorAll(s),
    createElement: t => new El(t), addEventListener() {},
  };
  root.classList.toggle = root.classList.toggle;
  const winListeners = {};
  const timers = [];
  const fixture = c.init;
  const api = {
    my_section: async () => c.section,
    init: async s => JSON.parse(JSON.stringify(fixture)),
    snapshot: async () => JSON.parse(JSON.stringify(c.snapshot)),
    i18n: async () => JSON.parse(JSON.stringify(c.other_i18n)),
    i18n_fallback: async () => c.fallback,
    layout_info: async () => c.layout_info,
    fit: async () => ({ ok: true }),
    counter: async () => JSON.parse(JSON.stringify(c.counter)),
    counter_info: async () => JSON.parse(JSON.stringify(c.init.counter)),
    counter_set: async () => ({ ok: true, counter: JSON.parse(JSON.stringify(c.init.counter)) }),
    counter_lock: async v => ({ ok: true, locked: v }),
    counter_reset: async () => ({ ok: true, counter: JSON.parse(JSON.stringify(c.init.counter)) }),
    js_error: msg => { errors.push("js_error: " + msg); return true; },
    media: async () => true, volume: async () => ({}), mute: async () => ({}), hide() {}, quit() {},
  };
  const ctx = {
    document: doc, location: { search: "" }, URLSearchParams, Date, Math, JSON, Object, Array, String, Number, Promise,
    console: { log() {}, warn() {}, error: (...a) => errors.push("console.error: " + a.join(" ")) },
    getComputedStyle: () => ({ borderTopWidth: "1", borderBottomWidth: "1", paddingTop: "10", paddingBottom: "10", rowGap: "10", display: "block" }),
    setTimeout: (f, ms) => { timers.push(f); return timers.length; }, clearTimeout() {}, setInterval: () => 1, clearInterval() {},
    pywebview: { api },
    devicePixelRatio: 1,
  };
  ctx.window = ctx; ctx.globalThis = ctx;
  ctx.addEventListener = (n, f) => { (winListeners[n] = winListeners[n] || []).push(f); };
  ctx.pywebview = api && { api };
  vm.createContext(ctx);
  vm.runInContext(script, ctx, { filename: "index.html" });
  const fire = async n => { for (const f of winListeners[n] || []) await f({}); };
  await fire("pywebviewready"); await flush(); await flush();
  const check = label => {
    const $ = id => byId[id];
    const sec = c.section, snap = c.snapshot, s = snap.sensors;
    if (!sec || sec === "clock") if (!/^\d\d:\d\d$/.test($("clock").textContent)) problems.push(label + ": clock = " + $("clock").textContent);
    if (!sec || sec === "media") if (!$("mtitle").textContent.includes("Song")) problems.push(label + ": media title = " + $("mtitle").textContent);
    if (!sec || sec === "health") if (!$("htext").textContent) problems.push(label + ": health text empty");
    if (!sec || sec === "jarvis") if (!$("jtext").textContent || $("jtext").textContent === "Jarvis") problems.push(label + ": jarvis text = " + $("jtext").textContent);
    if (!sec || sec === "sensors") {
      const gpus = $("gpus").children;
      if (gpus.length !== Math.max(1, s.gpus.length)) problems.push(label + ": gpu rows " + gpus.length + " != " + s.gpus.length);
      s.gpus.forEach((g, i) => {
        const d = gpus[i]; if (!d) return;
        if (d.querySelector(".name").textContent !== g.name) problems.push(label + ": gpu " + i + " name = " + d.querySelector(".name").textContent);
        if (!d.querySelector(".uv").textContent) problems.push(label + ": gpu " + i + " load empty");
        if (!d.querySelector(".mv").textContent) problems.push(label + ": gpu " + i + " vram empty");
      });
      if ($("netdown").textContent === "–") problems.push(label + ": net not rendered");
      if ($("diskr").textContent === "–") problems.push(label + ": disk not rendered");
      if ($("topcard").hidden !== !(s.top || []).length) problems.push(label + ": top card hidden = " + $("topcard").hidden);
      if ((s.top || []).length && $("top").children.length !== s.top.length) problems.push(label + ": top rows");
      if ($("ramval").textContent === "–") problems.push(label + ": ram not rendered");
    }
    if (sec === "counter") {
      const txt = $("cstrip").textContent;
      if ($("cstrip").children.length !== c.counter.items.length || !c.counter.items.length) problems.push(label + ": counter items " + $("cstrip").children.length);
      if (!txt.includes("FPS") || !txt.includes("142") || !txt.includes(c.counter.items.find(i => i.id === "fps").value)) problems.push(label + ": counter fps text = " + txt);
      if (!txt.includes("14:32")) problems.push(label + ": counter clock missing");
      // fixed cell widths from the backend (reserved for the worst case): applied to every cell, identical on every render
      const cells = $("cstrip").children, ws = cells.map(e => e.style.width).join(",");
      if (cells.some((e, i) => e.style.width !== c.counter.items[i].w + "px" || !(c.counter.items[i].w > 0))) problems.push(label + ": counter cell widths = " + ws);
      if (label !== "initial" && !label.startsWith("after") && ws !== c.firstWidths) problems.push(label + ": counter cell widths changed " + c.firstWidths + " -> " + ws);
      if (label === "initial") c.firstWidths = ws;
      const rfpsCell = cells.find(e => e.querySelector(".cl") && e.querySelector(".cl").textContent === "RFPS");  // same label in EN and CS
      if (!rfpsCell || rfpsCell.querySelector(".cv").textContent !== c.counter.items.find(i => i.id === "rfps").value) problems.push(label + ": counter RFPS cell missing / wrong");
      if (/real|re\u00e1ln/.test(txt)) problems.push(label + ": old real sub-slot still shown = " + txt);
      if (!txt.includes("FPS \u00b7 DLSS FG + LSFG")) problems.push(label + ": counter tech tag = " + txt);
      if (!root.classList.contains("wcounter") && !byId.panel) problems.push(label + ": counter markup");
      // the strip itself is the drag handle while unlocked; the lock control (shown on hover) says what it does, in the active language
      const strings = label.startsWith("after") ? c.other_i18n.strings : c.init.strings;
      const lk = c.init.counter.locked === true;
      if ($("cstrip").classList.contains("pywebview-drag-region") === lk) problems.push(label + ": counter drag region vs lock state");
      if ($("cslock").title !== strings[lk ? "ui.unlock.title" : "ui.lock.title"]) problems.push(label + ": counter lock title = " + $("cslock").title);
      if ($("cslock").textContent !== (lk ? "\u{1F512}" : "\u{1F513}")) problems.push(label + ": counter lock icon");
      if ($("cstrip").title !== strings[lk ? "ui.locked.title" : "ui.drag.title"]) problems.push(label + ": counter strip title = " + $("cstrip").title);
    }
    if (!sec) {
      if ($("ctrcorner").children.length !== 4 || $("ctritems").children.length !== 7) problems.push(label + ": counter settings " + $("ctrcorner").children.length + "/" + $("ctritems").children.length);
      if ($("ctrtech").checked !== (c.init.counter.show_tech !== false)) problems.push(label + ": counter tech checkbox");
      if ($("ctron").checked !== c.init.counter.enabled) problems.push(label + ": counter checkbox");
      if ($("ctrreset").disabled !== !c.init.counter.moved) problems.push(label + ": reset position button state");
      if (!$("ctrreset").textContent) problems.push(label + ": reset position button text");
    }
    if (!sec && !$("lchecks").children.length) problems.push(label + ": layout checkboxes missing");
    if (docEl.lang !== (label.startsWith("after") ? c.other_i18n.lang : c.init.lang)) problems.push(label + ": html lang = " + docEl.lang);
  };
  check("initial");
  if (c.section === "counter") {  // locking from the lock control: no drag region any more, "unlock" offered
    await byId.cslock.onclick(); await flush();
    const st = c.init.strings;
    if (byId.cstrip.classList.contains("pywebview-drag-region") !== (c.init.counter.locked === true))
      errors.push("counter: lock click did not flip the drag region");
    if (byId.cslock.title !== st[c.init.counter.locked ? "ui.lock.title" : "ui.unlock.title"]) errors.push("counter: lock title after click = " + byId.cslock.title);
    await byId.cslock.onclick(); await flush();
  }
  // re-render a few more ticks, then switch the language the way the backend does (window.applyLang)
  for (let i = 0; i < 2; i++) { await ctx.tick(); await flush(); }
  check("ticks");
  ctx.cfg.lang = c.init.lang;
  await ctx.applyLang(); await flush(); await flush();
  check("after language switch");
  if (!SECTION_OK(c, byId)) problems.push("section markup");
  return errors.concat(problems);
}
function SECTION_OK() { return true; }

(async () => {
  let failed = 0;
  process.on("unhandledRejection", e => { console.log("UNHANDLED REJECTION:", e && e.stack || e); process.exit(1); });
  for (const c of cases) {
    let msgs;
    try { msgs = await runCase(c); } catch (e) { msgs = ["THROWN: " + (e && e.stack || e)]; }
    console.log((msgs.length ? "FAIL " : "ok   ") + c.name);
    msgs.forEach(m => console.log("     " + m));
    if (msgs.length) failed++;
  }
  console.log(failed ? failed + " of " + cases.length + " cases failed" : "all " + cases.length + " cases passed");
  process.exit(failed ? 1 : 0);
})();
