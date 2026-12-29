/* pcbsmith playground: runs pcbsmith in the browser with Pyodide (validation, placement, preview). */
(function () {
  "use strict";

  const ZH = {
    "nav.examples": "示例", "nav.how": "工作原理", "nav.play": "在线试用", "nav.star": "Star", "lang.btn": "EN",
    "pg.kicker": "在线试用",
    "pg.title": "在浏览器里摆一块板",
    "pg.sub": "pcbsmith 直接在这个页面里运行（Python 编译成 WebAssembly）：检查你的规格、自动摆放所有元件，还能在网格上布线预览。Freerouting 布线、KiCad DRC 和给嘉立创的生产文件需要命令行版本，装一下 pip 包就行。",
    "pg.example": "示例", "pg.share": "复制链接", "pg.run": "开始摆放", "pg.route": "自动布线",
    "pg.loading": "正在加载 Python 和 pcbsmith（约 12 MB，之后会缓存）…",
    "pg.ready": "准备好了：编辑规格，然后点“开始摆放”（Ctrl+Enter）。",
    "pg.placing": "正在检查规格并摆放元件…",
    "pg.done": "摆放完成", "pg.failed": "规格有问题，请按下面的提示修改：",
    "pg.routing": "正在浏览器里布线（网格布线器，几秒到几十秒）…",
    "pg.routed": "已在浏览器里布线（预览：命令行版用 Freerouting 布线并跑 KiCad DRC）",
    "pg.dlr": "下载 KiCad 板子（预览布线）", "st.routed": "已布线",
    "pg.lg.top": "顶层焊盘", "pg.lg.back": "背面焊盘 / 走线", "pg.lg.rat": "飞线（待布线）", "pg.lg.pair": "差分对", "pg.lg.ko": "禁布区",
    "pg.dl": "下载 KiCad 板子（未布线）", "pg.dlspec": "下载规格",
    "pg.hint": "完整构建还会做自动布线（Freerouting）、带 ERC 的原理图、KiCad DRC、Gerber、BOM 和贴片坐标。按立创料号导入元件、使用完整的 KiCad 库也需要命令行版本。",
    "pg.foot": "基于 Pyodide 运行。内置的 KiCad 库子集采用 CC-BY-SA 4.0 许可（见 KICAD-LIBRARIES.txt）。",
    "pg.copied": "链接已复制", "pg.loadfail": "加载失败：",
    "st.parts": "元件", "st.board": "板子", "st.nets": "网络", "st.jlc": "嘉立创基础/扩展", "st.back": "背面元件",
    "st.pair": "差分对", "st.time": "用时",
    "d.title": "用一句话描述电路，Claude 来写规格", "d.badge": "使用你自己的 Anthropic API Key · 只在这个页面里运行",
    "d.placeholder": "例如：USB-C 供电的 ESP32-C3 板子，带 BME280 温湿度气压传感器、两个按键和一个状态灯",
    "d.key": "Anthropic API Key（只保存在这个浏览器里）", "d.remember": "记住", "d.go": "开始设计", "d.stop": "停止",
  };
  const EN = {
    "pg.ready": "Ready: edit the spec, then press “Place it” (Ctrl+Enter).",
    "pg.placing": "Checking the spec and placing parts…",
    "pg.done": "Placed", "pg.failed": "The spec needs a fix — every problem is listed below:",
    "pg.routing": "Routing in your browser (a grid router: seconds to a minute)…",
    "pg.routed": "Routed in your browser (a preview: the CLI routes with Freerouting and checks with KiCad DRC)",
    "pg.dlr": "Download KiCad board (preview routing)", "st.routed": "routed",
    "pg.copied": "Link copied", "pg.loadfail": "Could not load: ", "lang.btn": "中文",
    "st.parts": "parts", "st.board": "board", "st.nets": "nets", "st.jlc": "JLCPCB basic/extended", "st.back": "on the back",
    "st.pair": "diff pair", "st.time": "time",
  };
  document.querySelectorAll("[data-i18n]").forEach(el => { EN[el.dataset.i18n] = EN[el.dataset.i18n] ?? el.textContent; });
  document.querySelectorAll("[data-i18n-ph]").forEach(el => { EN[el.dataset.i18nPh] = EN[el.dataset.i18nPh] ?? el.placeholder; });

  let lang = "en";
  try {
    lang = localStorage.getItem("pcbsmith-lang") || ((navigator.language || "").toLowerCase().startsWith("zh") ? "zh" : "en");
  } catch (e) { /* private mode */ }
  const t = key => (lang === "zh" ? ZH[key] : EN[key]) ?? EN[key] ?? key;
  let statusKey = "pg.loading", statusExtra = "";

  function applyLang() {
    document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
    document.querySelectorAll("[data-i18n]").forEach(el => { el.textContent = t(el.dataset.i18n); });
    document.querySelectorAll("[data-i18n-ph]").forEach(el => { el.placeholder = t(el.dataset.i18nPh); });
    document.getElementById("lang").textContent = t("lang.btn");
    setStatus(statusKey, statusState, statusExtra);
    if (lastResult) showResult(lastResult, lastMs);
  }
  document.getElementById("lang").addEventListener("click", () => {
    lang = lang === "zh" ? "en" : "zh";
    try { localStorage.setItem("pcbsmith-lang", lang); } catch (e) { /* ignore */ }
    applyLang();
  });

  const $ = id => document.getElementById(id);
  const spec = $("spec"), run = $("run"), routeBtn = $("route"), sel = $("example");
  let statusState = "";
  function setStatus(key, state = "", extra = "") {
    statusKey = key; statusState = state; statusExtra = extra;
    $("status").className = "pg-status" + (state ? " " + state : "");
    if (key) $("status-text").textContent = t(key) + extra;
  }

  // ------------------------------------------------------------------ examples + sharing
  let manifest = null;
  function specFromHash() {
    const m = location.hash.match(/^#spec=(.+)$/);
    if (!m) return null;
    try {
      const bin = atob(m[1].replace(/-/g, "+").replace(/_/g, "/"));
      return new TextDecoder().decode(Uint8Array.from(bin, c => c.charCodeAt(0)));
    } catch (e) { return null; }
  }
  $("share").addEventListener("click", async () => {
    const bytes = new TextEncoder().encode(spec.value);
    let bin = "";
    bytes.forEach(b => { bin += String.fromCharCode(b); });
    const url = location.href.split("#")[0] + "#spec=" + btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    history.replaceState(null, "", url);
    try { await navigator.clipboard.writeText(url); } catch (e) { /* not allowed: the URL bar has it */ }
    const btn = $("share"), old = btn.textContent;
    btn.textContent = t("pg.copied");
    setTimeout(() => { btn.textContent = old; }, 1400);
  });
  sel.addEventListener("change", () => {
    const ex = manifest.examples.find(e => e.key === sel.value);
    if (ex) { spec.value = ex.yaml; history.replaceState(null, "", location.href.split("#")[0]); place(); }
  });
  spec.addEventListener("keydown", e => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); place(); }
    if (e.key === "Tab") {           // two spaces instead of leaving the editor
      e.preventDefault();
      const s = spec.selectionStart;
      spec.setRangeText("  ", s, spec.selectionEnd, "end");
    }
  });
  run.addEventListener("click", () => place());
  routeBtn.addEventListener("click", () => place(true));

  // ------------------------------------------------------------------ results
  let lastResult = null, lastMs = 0;
  function download(name, text, type = "text/plain") {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type }));
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }
  $("dl-pcb").addEventListener("click", () => {
    if (!lastResult || !lastResult.ok) return;
    download(lastResult.name + ".kicad_pcb", lastResult.kicad_pcb);
    download(lastResult.name + ".kicad_pro", lastResult.kicad_pro, "application/json");
  });
  $("dl-spec").addEventListener("click", () => download(((lastResult && lastResult.name) || "board") + ".yaml", spec.value));

  function showResult(r, ms) {
    const msgs = $("msgs");
    msgs.innerHTML = "";
    const add = (text, cls) => { const li = document.createElement("li"); li.className = cls; li.textContent = text; msgs.appendChild(li); };
    (r.errors || []).forEach(x => add("✗ " + x, "err"));
    (r.warnings || []).forEach(x => add("! " + x, "warn"));
    if (!r.ok) {
      setStatus("pg.failed", "err");
      $("stats").hidden = $("board").hidden = $("legend").hidden = $("next").hidden = true;
      return;
    }
    const s = r.stats;
    const chips = [
      [t("st.parts"), s.parts], [t("st.board"), `${+s.width.toFixed(2)}×${+s.height.toFixed(2)} mm` + (s.layers !== 2 ? ` · ${s.layers}L` : "")],
      [t("st.nets"), s.nets], [t("st.jlc"), `${s.basic} / ${s.extended}`],
    ];
    if (s.back.length) chips.push([t("st.back"), s.back.join(" ")]);
    s.pairs.forEach(p => chips.push([t("st.pair"), `${p.nets.join("/")} ${p.width}/${p.gap} mm` + (p.controlled ? ` ≈${p.ohm} Ω` : "")]));
    if (s.routing) chips.push([t("st.routed"), `${s.routing.routed}/${s.routing.total} · ${s.routing.vias} vias`]);
    chips.push([t("st.time"), `${(ms / 1000).toFixed(1)} s`]);
    $("stats").innerHTML = chips.map(([k, v]) => `<span class="st"><b>${String(v).replace(/</g, "&lt;")}</b>${k}</span>`).join("");
    $("board").innerHTML = r.svg;
    $("stats").hidden = $("board").hidden = $("legend").hidden = $("next").hidden = false;
    $("cmd").textContent = `pip install pcbsmith && pcbsmith build ${r.name}.yaml`;
    const dl = $("dl-pcb");
    dl.dataset.i18n = s.routing ? "pg.dlr" : "pg.dl";
    dl.textContent = t(dl.dataset.i18n);
    if (s.routing) setStatus("pg.routed", "ok", ` — ${r.name}`);
    else setStatus("pg.done", "ok", ` — ${r.name}`);
  }

  // ------------------------------------------------------------------ pyodide
  let py = null, runSpec = null, busy = false;
  async function place(route = false) {
    if (!runSpec || busy) return;
    busy = true; run.disabled = routeBtn.disabled = true;
    setStatus(route ? "pg.routing" : "pg.placing");
    await new Promise(r => setTimeout(r, 30));          // let the status paint first
    const t0 = performance.now();
    try {
      const r = JSON.parse(runSpec(spec.value, route));
      lastResult = r; lastMs = performance.now() - t0;
      showResult(r, lastMs);
    } catch (e) {
      lastResult = { ok: false, errors: [String(e)] };
      showResult(lastResult, 0);
    } finally {
      busy = false; run.disabled = routeBtn.disabled = false;
    }
  }

  async function boot() {
    try {
      manifest = await (await fetch("manifest.json", { cache: "no-cache" })).json();
      const v = manifest.build ? `?v=${manifest.build}` : "";       // a new build is fetched, not cached
      manifest.examples.forEach(e => {
        const o = document.createElement("option");
        o.value = e.key; o.textContent = e.title;
        sel.appendChild(o);
      });
      const shared = specFromHash();
      const wanted = (location.hash.match(/^#example=([\w.-]+)$/) || [])[1];
      const exHash = wanted && manifest.examples.find(e => e.key === wanted);
      spec.value = shared || (exHash ? exHash.yaml : manifest.examples[0].yaml);
      if (shared) sel.selectedIndex = -1;
      else if (exHash) sel.value = exHash.key;
      const base = `https://cdn.jsdelivr.net/pyodide/v${manifest.pyodide}/full/`;
      await new Promise((ok, bad) => {
        const s = document.createElement("script");
        s.src = base + "pyodide.js"; s.onload = ok; s.onerror = () => bad(new Error("pyodide.js"));
        document.head.appendChild(s);
      });
      py = await loadPyodide({ indexURL: base });
      await py.loadPackage(["pyyaml", "micropip"]);
      const [lib, whl] = await Promise.all([
        fetch("kicadlib.json" + v).then(r => r.json()),
        fetch(manifest.wheel + v).then(r => r.arrayBuffer()),
      ]);
      const FS = py.FS;
      const mk = p => { try { FS.mkdirTree(p); } catch (e) { /* exists */ } };
      mk("/kicad/footprints"); mk("/kicad/symbols");
      for (const [id, text] of Object.entries(lib.footprints)) {
        const [l, n] = id.split(":");
        mk(`/kicad/footprints/${l}.pretty`);
        FS.writeFile(`/kicad/footprints/${l}.pretty/${n}.kicad_mod`, text);
      }
      for (const [l, text] of Object.entries(lib.symbols)) FS.writeFile(`/kicad/symbols/${l}.kicad_sym`, text);
      FS.writeFile("/tmp/" + manifest.wheel, new Uint8Array(whl));
      await py.runPythonAsync(`
import os, micropip
os.environ["PCBSMITH_KICAD_SHARE"] = "/kicad"
await micropip.install("emfs:/tmp/${manifest.wheel}", deps=False)
from pcbsmith.playground import run
`);
      runSpec = py.globals.get("run");
      run.disabled = routeBtn.disabled = false;
      setStatus("pg.ready", "ok");
      place();
      exposeApi();
    } catch (e) {
      setStatus("pg.loadfail", "err", String(e && e.message || e));
    }
  }

  // ------------------------------------------------------------------ API for describe.js (Claude agent)
  let apiResolve;
  const apiReady = new Promise(r => { apiResolve = r; });
  window.pcbsmithPlayground = {
    ready: apiReady,
    lang: () => lang,
  };
  function exposeApi() {
    let catalog, reference;
    try {
      catalog = py.runPython("from pcbsmith.playground import catalog; catalog()");
      reference = py.runPython("from pcbsmith.playground import reference; reference()");
    } catch (e) {
      window.pcbsmithPlayground.error = String(e && e.message || e);
      console.error("pcbsmith playground API:", e);
      apiResolve(window.pcbsmithPlayground);
      return;
    }
    const examples = Object.fromEntries(manifest.examples.map(e => [e.key, e.yaml]));
    Object.assign(window.pcbsmithPlayground, {
      catalog, reference, examples,
      setSpec(text) { spec.value = text; sel.selectedIndex = -1; },
      check(text) {                      // run pcbsmith on a spec; show it; return the result object
        const t0 = performance.now();
        const r = JSON.parse(runSpec(text));
        lastResult = r; lastMs = performance.now() - t0;
        showResult(r, lastMs);
        return r;
      },
      route(text) {                      // the same, routed by the in-page grid router
        const t0 = performance.now();
        const r = JSON.parse(runSpec(text, true));
        lastResult = r; lastMs = performance.now() - t0;
        showResult(r, lastMs);
        return r;
      },
      status(text, state = "") {
        statusKey = ""; statusState = state; statusExtra = "";
        $("status").className = "pg-status" + (state ? " " + state : "");
        $("status-text").textContent = text;
      },
    });
    apiResolve(window.pcbsmithPlayground);
  }

  applyLang();
  boot();
})();
