/* pcbsmith playground: runs pcbsmith in the browser with Pyodide (validation, placement, routing,
   preview) -- in a Web Worker (assets/pyworker.js), away from the API key field. */
(function () {
  "use strict";

  const ZH = {
    "nav.examples": "示例", "nav.how": "工作原理", "nav.play": "在线试用", "nav.star": "Star", "lang.btn": "EN",
    "pg.kicker": "在线试用",
    "pg.title": "在浏览器里摆一块板",
    "pg.sub": "pcbsmith 直接在这个页面里运行（WebAssembly）：检查规格、自动摆放所有元件、布线预览，并列出工程师需要审查的项目。Freerouting 布线、KiCad DRC 和下单用的生产文件由命令行版本生成。",
    "pg.example": "示例", "pg.share": "复制链接", "pg.run": "开始摆放", "pg.route": "自动布线",
    "pg.loading": "正在加载 Python 和 pcbsmith（约 12 MB，之后会缓存）…",
    "pg.ready": "准备好了：编辑规格，然后点“开始摆放”（Ctrl+Enter）。",
    "pg.placing": "正在检查规格并摆放元件…",
    "pg.done": "摆放完成", "pg.failed": "规格有问题，请按下面的提示修改：",
    "pg.routing": "正在浏览器里布线（网格布线器，几秒到几十秒）…",
    "pg.partial": "预览布线未完成，请查看提示并用命令行重新布线和检查",
    "pg.routed": "已在浏览器里布线（预览：命令行版用 Freerouting 布线并跑 KiCad DRC）",
    "pg.dlr": "下载 KiCad 板子（预览布线）", "st.routed": "已布线",
    "pg.lg.top": "顶层焊盘", "pg.lg.back": "背面焊盘 / 走线", "pg.lg.rat": "飞线（待布线）", "pg.lg.pair": "差分对", "pg.lg.ko": "禁布区",
    "pg.dl": "下载 KiCad 板子（未布线）", "pg.dlspec": "下载规格",
    "pg.hint": "完整构建还会做自动布线（Freerouting）、带 ERC 的原理图、KiCad DRC、Gerber、BOM、贴片坐标、STEP 三维模型和需要签核的审查清单。按立创料号导入元件、使用完整的 KiCad 库也需要命令行版本。",
    "pg.foot": "基于 Pyodide 运行。内置的 KiCad 库子集采用 CC-BY-SA 4.0 许可（见 KICAD-LIBRARIES.txt）。",
    "pg.copied": "链接已复制", "pg.loadfail": "加载失败：",
    "st.parts": "元件", "st.board": "板子", "st.nets": "网络", "st.jlc": "嘉立创基础/扩展", "st.back": "背面元件",
    "st.pair": "差分对", "st.time": "用时",
    "d.title": "用一句话描述电路，AI 来写规格", "d.badge": "自带任意服务商的 Key，或者不用 Key · 只在这个页面里运行",
    "d.placeholder": "例如：USB-C 供电的 ESP32-C3 板子，带 BME280 温湿度气压传感器、两个按键和一个状态灯",
    "d.provider": "服务商", "d.model": "模型", "d.base": "服务器地址",
    "d.remember": "在这台设备上记住", "d.forget": "删除 Key", "d.getkey": "获取 Key ↗", "d.go": "开始设计", "d.stop": "停止",
    "d.note": "Key 只会发给你选的服务商，不经过任何 pcbsmith 服务器（本来就没有服务器）；默认只留在页面内存里，勾选“记住”才存进这个浏览器，点“删除 Key”立即清除。页面脚本全部来自本站，Python 在隔离的 Worker 里运行、拿不到 Key，内容安全策略只允许页面连接列出的服务商。建议给这里单独建一个设了额度上限的 Key。",
    "d.nokey": "没有 API Key？用任何聊天机器人（ChatGPT、Claude、Kimi、豆包、DeepSeek……）",
    "d.nokey1": "先在上面写好描述，然后复制提示词，粘贴给聊天机器人。", "d.copyprompt": "复制提示词",
    "d.nokey2": "把它回复的内容整段粘贴到这里：", "d.usepaste": "检查并摆放", "d.copyfix": "复制修改意见",
    "d.safety": "Key 是怎么保证安全的",
    "tab.board": "板子", "tab.review": "审查清单", "tab.bom": "物料清单", "tab.notes": "提示",
    "pg.fit": "适应窗口", "pg.marks": "1 脚 / 极性", "pg.rats": "飞线",
    "rv.dl": "下载审查清单（.md）",
    "rv.intro": "工程师在下单前要逐项检查的清单。命令行版会把它连同签核（pcbsmith signoff）写到板子旁边：",
    "rv.ok": "通过", "rv.check": "待检查", "rv.warn": "需注意",
    "rv.sec.scope": "适合用 pcbsmith 吗？", "rv.sec.schematic": "原理图", "rv.sec.layout": "布局布线",
    "rv.sec.parts": "元件与贴片", "rv.sec.order": "首次下单",
    "rv.fit.standard": "标准板子", "rv.fit.caution": "需要工程师看一下", "rv.fit.expert": "需要专家做版图审查",
    "rv.bringup": "首批板子的调试步骤（命令行版写成 -bringup.md）",
    "bom.refs": "位号", "bom.qty": "数量", "bom.value": "型号/值", "bom.fp": "封装", "bom.lcsc": "立创编号", "bom.type": "类型",
    "bom.sum": "{lines} 行，{parts} 个元件；{basic} 行基础库，{ext} 行扩展库，{hand} 个需要自己焊。",
    "bom.hand": "自己焊",
  };
  const EN = {
    "pg.ready": "Ready: edit the spec, then press “Place it” (Ctrl+Enter).",
    "pg.placing": "Checking the spec and placing parts…",
    "pg.done": "Placed", "pg.failed": "The spec needs a fix — every problem is listed below:",
    "pg.routing": "Routing in your browser (a grid router: seconds to a minute)…",
    "pg.partial": "Incomplete preview routing. Check the notes and reroute with the CLI.",
    "pg.routed": "Routed in your browser (a preview: the CLI routes with Freerouting and checks with KiCad DRC)",
    "pg.dlr": "Download KiCad board (preview routing)", "st.routed": "routed",
    "pg.copied": "Link copied", "pg.loadfail": "Could not load: ", "lang.btn": "中文",
    "st.parts": "parts", "st.board": "board", "st.nets": "nets", "st.jlc": "JLCPCB basic/extended", "st.back": "on the back",
    "st.pair": "diff pair", "st.time": "time",
    "rv.dl": "Download the checklist (.md)",
    "rv.intro": "What an engineer should check before this board is ordered. The CLI writes it next to the board, with a sign-off (pcbsmith signoff):",
    "rv.ok": "OK", "rv.check": "CHECK", "rv.warn": "WARN",
    "rv.sec.scope": "Is this a board for pcbsmith?", "rv.sec.schematic": "Schematic", "rv.sec.layout": "Layout",
    "rv.sec.parts": "Parts and assembly", "rv.sec.order": "First order",
    "rv.fit.standard": "Standard board", "rv.fit.caution": "Have an engineer check it", "rv.fit.expert": "Needs an expert layout review",
    "rv.bringup": "Bring-up plan for the first boards (the CLI writes it as -bringup.md)",
    "bom.refs": "Refs", "bom.qty": "Qty", "bom.value": "Value / part", "bom.fp": "Footprint", "bom.lcsc": "LCSC", "bom.type": "Type",
    "bom.sum": "{lines} lines, {parts} parts; {basic} basic and {ext} extended JLCPCB lines, {hand} to fit by hand.",
    "bom.hand": "by hand",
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
    document.dispatchEvent(new Event("pcbsmith-lang"));
  }
  document.getElementById("lang").addEventListener("click", () => {
    lang = lang === "zh" ? "en" : "zh";
    try { localStorage.setItem("pcbsmith-lang", lang); } catch (e) { /* ignore */ }
    applyLang();
  });

  const $ = id => document.getElementById(id);
  const spec = $("spec"), run = $("run"), routeBtn = $("route"), sel = $("example");
  const esc = s => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

  // ------------------------------------------------------------------ editor: highlighting + line numbers
  function highlightValue(s) {
    return s
      .replace(/("[^"]*")/g, '<span class="y-str">$1</span>')
      .replace(/([{,]\s*)([A-Za-z_][\w-]*)(:)/g, '$1<span class="y-key">$2</span>$3')
      .replace(/\b([A-Z]{1,3}\d+\.[\w+\-/]+)/g, '<span class="y-ref">$1</span>')
      .replace(/(^|[\s\[,:])(-?\d+(?:\.\d+)?(?:[kKMunpµ]F?|uF|nF|pF|mm)?)(?=[\s,\]}]|$)/g, '$1<span class="y-num">$2</span>')
      .replace(/([{}\[\]])/g, '<span class="y-pun">$1</span>');
  }
  function highlightYaml(src) {
    return src.split("\n").map(line => {
      let code = line, comment = "";
      const m = line.match(/^(.*?)(\s#.*|^#.*)$/);
      if (m && !/"[^"]*#[^"]*"/.test(line)) { code = m[1]; comment = m[2]; }
      let out = esc(code);
      const km = out.match(/^(\s*)([^\s:#][^:]*?)(:)(\s|$)(.*)$/);
      out = km ? km[1] + '<span class="y-key">' + km[2] + "</span>" + km[3] + km[4] + highlightValue(km[5])
               : highlightValue(out);
      return out + (comment ? '<span class="y-com">' + esc(comment) + "</span>" : "");
    }).join("\n");
  }
  const hl = $("spec-hl"), gutter = $("gutter");
  let lastLines = 0;
  function paintEditor() {
    hl.innerHTML = highlightYaml(spec.value) + "\n";      // a trailing newline keeps the last line's height
    const n = spec.value.split("\n").length;
    if (n !== lastLines) {
      lastLines = n;
      gutter.textContent = Array.from({ length: n }, (_, i) => i + 1).join("\n") + "\n";
    }
    syncScroll();
  }
  function syncScroll() {
    hl.parentElement.scrollTop = spec.scrollTop;
    hl.parentElement.scrollLeft = spec.scrollLeft;
    gutter.scrollTop = spec.scrollTop;
  }
  spec.addEventListener("input", paintEditor);
  spec.addEventListener("scroll", syncScroll);
  function setSpecText(text) { spec.value = text; paintEditor(); }

  // ------------------------------------------------------------------ result tabs
  const tabs = $("tabs");
  function showTab(name) {
    tabs.querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.tab === name));
    document.querySelectorAll(".pg-panel").forEach(p => p.classList.toggle("on", p.dataset.panel === name));
  }
  tabs.addEventListener("click", e => { const b = e.target.closest("button[data-tab]"); if (b) showTab(b.dataset.tab); });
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
    if (ex) { setSpecText(ex.yaml); history.replaceState(null, "", location.href.split("#")[0]); place(); }
  });
  spec.addEventListener("keydown", e => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); place(); }
    if (e.key === "Tab") {           // two spaces instead of leaving the editor
      e.preventDefault();
      const s = spec.selectionStart;
      spec.setRangeText("  ", s, spec.selectionEnd, "end");
      paintEditor();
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

  const ZH_TITLES = [
    [/^Board type$/, "板子类型"], [/^Power tree$/, "电源树"], [/^Pull-up and pull-down resistors$/, "上拉 / 下拉电阻"],
    [/^Reset, enable and boot pins$/, "复位、使能和启动引脚"], [/^Decoupling capacitors$/, "去耦电容"],
    [/^Part notes$/, "元件注意事项"], [/^KiCad DRC and ERC$/, "KiCad DRC 和 ERC"], [/^Copper for the current$/, "走线载流"],
    [/^Polarity and pin 1$/, "极性与 1 脚"], [/^Mechanical fit$/, "机械结构（外壳）"], [/^Stock and price$/, "库存与价格"],
    [/^Prototype batch first$/, "先小批量打样"], [/^Order exactly these files$/, "按这次生成的文件下单"],
    [/^Crystal (\S+)$/, "晶振 $1"], [/^Antenna of (\S+)$/, "$1 的天线"], [/^(\S+) pin assignment \((.*)\)$/, "$1 引脚分配（$2）"],
    [/^Footprints imported from LCSC$/, "从立创导入的封装"], [/^LCSC numbers you chose$/, "你指定的立创编号"],
    [/^Placement rotations \((.*)'s SMT preview\)$/, "贴片角度（在 $1 的 SMT 预览里核对）"],
    [/^Parts you fit yourself$/, "需要自己焊的元件"], [/^Design review finding$/, "设计审查发现"],
    [/^Mains \/ hazardous voltage$/, "市电 / 危险电压"], [/^30-60 V nets$/, "30-60 V 网络"], [/^Relay contacts$/, "继电器触点"],
    [/^Isolation barrier$/, "隔离带"], [/^Switching regulator$/, "开关电源"], [/^High current$/, "大电流"],
    [/^High-speed interface$/, "高速接口"], [/^Precision analog$/, "精密模拟"], [/^RF$/, "射频"],
  ];
  function trTitle(title) {
    if (lang !== "zh") return title;
    for (const [re, zh] of ZH_TITLES) if (re.test(title)) return title.replace(re, zh);
    return title;
  }
  function renderReview(rv) {
    const box = $("review");
    if (!rv || rv.error || !rv.items) { box.innerHTML = rv && rv.error ? `<p class="rv-intro">${esc(rv.error)}</p>` : ""; return 0; }
    const sc = rv.scope;
    const flags = (sc.flags || []).map(f => `<li><b>${esc(trTitle(f.title))}</b> — ${esc(f.detail)}</li>`).join("");
    const secs = ["scope", "schematic", "layout", "parts", "order"];
    let html = `<div class="rv-scope ${esc(sc.fit)}"><b>${esc(t("rv.fit." + sc.fit))}:</b> ${esc(sc.summary)}` +
      (flags ? `<ul>${flags}</ul>` : "") + `</div>` +
      `<p class="rv-intro">${esc(t("rv.intro"))} <code>${esc(lastResult.name)}-review.html</code> ` +
      `<button type="button" class="btn btn-ghost btn-sm" id="dl-review">${esc(t("rv.dl"))}</button></p>`;
    for (const sec of secs) {
      const items = rv.items.filter(i => i.section === sec);
      if (!items.length) continue;
      html += `<p class="rv-sec">${esc(t("rv.sec." + sec))}</p>`;
      for (const it of items) {
        const det = !it.details.length ? "" : it.id === "sch.power"
          ? `<pre>${esc(it.details.join("\n"))}</pre>`
          : `<ul>${it.details.map(d => `<li>${esc(d)}</li>`).join("")}</ul>`;
        html += `<details class="rv-item"${it.status === "warn" ? " open" : ""}><summary><span class="rv-chip ${it.status}">` +
          `${esc(t("rv." + it.status))}</span><span class="t">${esc(trTitle(it.title))}</span></summary><p>${esc(it.text)}</p>${det}</details>`;
      }
    }
    if (rv.bringup && rv.bringup.length) {
      html += `<p class="rv-sec">${esc(t("rv.bringup"))}</p><details class="rv-item"><summary><span class="t">` +
        `${rv.bringup.length} steps</span></summary><ul>` +
        rv.bringup.map(b => `<li><b>${esc(b.step)}</b><ul>${b.lines.map(l => `<li>${esc(l)}</li>`).join("")}</ul></li>`).join("") +
        `</ul></details>`;
    }
    box.innerHTML = html;
    const dl = document.getElementById("dl-review");
    if (dl) dl.addEventListener("click", () => download(lastResult.name + "-review.md", lastResult.review_md || "",
                                                        "text/markdown"));
    return rv.counts.warn || 0;
  }

  function renderBom(bom) {
    const box = $("bom");
    if (!bom || !bom.length) { box.innerHTML = ""; return 0; }
    const rows = bom.map(l => {
      const lcsc = l.lcsc ? `<a href="https://www.lcsc.com/product-detail/${encodeURIComponent(l.lcsc)}.html" target="_blank" rel="noopener noreferrer">${esc(l.lcsc)}</a>` : "";
      const type = l.lcsc ? `<span class="jlc ${esc(l.jlc || "")}">${esc(l.jlc || "?")}</span>` : `<span class="jlc">${esc(t("bom.hand"))}</span>`;
      return `<tr><td class="refs">${esc(l.refs.join(", "))}</td><td>${l.qty}</td><td>${esc(l.value)}</td>` +
        `<td>${esc(l.footprint)}</td><td>${lcsc} ${type}</td></tr>`;
    }).join("");
    const parts = bom.reduce((n, l) => n + l.qty, 0);
    const basic = bom.filter(l => l.jlc === "basic").length, ext = bom.filter(l => l.jlc === "extended").length;
    const hand = bom.filter(l => !l.lcsc).reduce((n, l) => n + l.qty, 0);
    const sum = t("bom.sum").replace("{lines}", bom.length).replace("{parts}", parts).replace("{basic}", basic)
      .replace("{ext}", ext).replace("{hand}", hand);
    box.innerHTML = `<p class="bom-sum">${esc(sum)}</p><div class="bom-wrap"><table class="bom"><thead><tr>` +
      `<th>${esc(t("bom.refs"))}</th><th>${esc(t("bom.qty"))}</th><th>${esc(t("bom.value"))}</th><th>${esc(t("bom.fp"))}</th>` +
      `<th>${esc(t("bom.lcsc"))}</th></tr></thead><tbody>${rows}</tbody></table></div>`;
    return bom.length;
  }

  // board view: zoom (wheel, buttons), pan (drag), hover read-out, overlays
  let view = null;
  function setupBoard() {
    const svg = $("board").querySelector("svg");
    if (!svg) return;
    svg.removeAttribute("width"); svg.removeAttribute("height");
    const vb = svg.getAttribute("viewBox").split(/\s+/).map(Number);
    view = { svg, home: vb.slice(), vb: vb.slice() };
    if (keepView && keepView.length === 4) { view.vb = keepView.slice(); apply(); }
  }
  let keepView = null;
  function apply() { if (view) view.svg.setAttribute("viewBox", view.vb.map(v => +v.toFixed(3)).join(" ")); }
  function zoom(f, cx = 0.5, cy = 0.5) {
    if (!view) return;
    const [x, y, w, h] = view.vb;
    const nw = Math.min(view.home[2] * 1.5, Math.max(view.home[2] / 12, w * f)), nh = nw * h / w;
    view.vb = [x + (w - nw) * cx, y + (h - nh) * cy, nw, nh];
    apply();
  }
  $("zoom-in").addEventListener("click", () => zoom(1 / 1.4));
  $("zoom-out").addEventListener("click", () => zoom(1.4));
  $("zoom-fit").addEventListener("click", () => { if (view) { view.vb = view.home.slice(); apply(); } });
  const board = $("board");
  board.addEventListener("wheel", e => {
    if (!view) return;
    e.preventDefault();
    const r = view.svg.getBoundingClientRect();
    zoom(e.deltaY > 0 ? 1.15 : 1 / 1.15, (e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height);
  }, { passive: false });
  let drag = null;
  board.addEventListener("pointerdown", e => {
    if (!view || e.button !== 0) return;
    drag = { x: e.clientX, y: e.clientY, vb: view.vb.slice() };
    view.svg.classList.add("panning");
    board.setPointerCapture(e.pointerId);
  });
  board.addEventListener("pointermove", e => {
    if (drag && view) {
      const r = view.svg.getBoundingClientRect();
      const dx = (e.clientX - drag.x) * drag.vb[2] / r.width, dy = (e.clientY - drag.y) * drag.vb[3] / r.height;
      view.vb = [drag.vb[0] - dx, drag.vb[1] - dy, drag.vb[2], drag.vb[3]];
      apply();
      return;
    }
    const el = e.target.closest && e.target.closest("rect, circle, g.mark");
    const title = el && (el.querySelector(":scope > title") || (el.parentElement && el.parentElement.querySelector(":scope > title")));
    $("hover").textContent = title ? title.textContent : "";
  });
  const endDrag = () => { drag = null; if (view) view.svg.classList.remove("panning"); };
  board.addEventListener("pointerup", endDrag);
  board.addEventListener("pointercancel", endDrag);
  board.addEventListener("dblclick", () => { if (view) { view.vb = view.home.slice(); apply(); } });
  const marks = $("show-marks"), rats = $("show-rats");
  function overlays() {
    board.classList.toggle("no-marks", !marks.checked);
    board.classList.toggle("no-rats", !rats.checked);
  }
  marks.addEventListener("change", overlays);
  rats.addEventListener("change", overlays);
  overlays();

  function showResult(r, ms) {
    const msgs = $("msgs");
    msgs.innerHTML = "";
    const add = (text, cls) => { const li = document.createElement("li"); li.className = cls; li.textContent = text; msgs.appendChild(li); };
    (r.errors || []).forEach(x => add("✗ " + x, "err"));
    (r.warnings || []).forEach(x => add("! " + x, "warn"));
    const nb = $("badge-notes");
    nb.textContent = (r.errors || []).length + (r.warnings || []).length || "";
    nb.className = "badge" + ((r.errors || []).length ? " err" : "");
    tabs.hidden = false;
    if (!r.ok) {
      setStatus("pg.failed", "err");
      $("stats").hidden = $("board").hidden = $("legend").hidden = $("next").hidden = $("boardbar").hidden = true;
      $("review").innerHTML = $("bom").innerHTML = "";
      $("badge-review").textContent = $("badge-bom").textContent = "";
      showTab("notes");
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
    $("stats").innerHTML = chips.map(([k, v]) => `<span class="st"><b>${esc(v)}</b>${esc(k)}</span>`).join("");
    const sameBoard = view && lastBoardName === r.name;
    keepView = sameBoard ? view.vb.slice() : null;
    lastBoardName = r.name;
    $("board").innerHTML = r.svg;
    setupBoard();
    $("stats").hidden = $("board").hidden = $("legend").hidden = $("next").hidden = $("boardbar").hidden = false;
    const warn = renderReview(r.review);
    const rb = $("badge-review");
    rb.textContent = warn ? warn : (r.review && r.review.items ? r.review.items.length : "");
    rb.className = "badge" + (warn ? " warn" : "");
    $("badge-bom").textContent = renderBom(r.bom) || "";
    $("cmd").textContent = `pip install pcbsmith && pcbsmith build ${r.name}.yaml`;
    const dl = $("dl-pcb");
    dl.dataset.i18n = s.routing ? "pg.dlr" : "pg.dl";
    dl.textContent = t(dl.dataset.i18n);
    if (document.querySelector(".pg-panel.on[data-panel='notes']") && !(r.errors || []).length) showTab("board");
    if (s.routing && (s.routing.routed < s.routing.total || s.routing.violations || s.routing.failed.length))
      setStatus("pg.partial", "warn", ` — ${r.name}`);
    else if (s.routing) setStatus("pg.routed", "ok", ` — ${r.name}`);
    else setStatus("pg.done", "ok", ` — ${r.name}`);
  }
  let lastBoardName = null;

  // ------------------------------------------------------------------ pyodide
  // ------------------------------------------------------------------ Python, in a worker
  // Pyodide and pcbsmith run in assets/pyworker.js: the third-party Python runtime never shares a
  // context with an API key typed into this page, and the page stays responsive while it works.
  let worker = null, workerReady = false, busy = false, seq = 0;
  const pending = new Map();
  function call(cmd, args) {
    return new Promise((resolve, reject) => {
      const id = ++seq;
      pending.set(id, { resolve, reject });
      worker.postMessage({ id, cmd, args });
    });
  }
  async function runSpec(text, route = false) {
    return JSON.parse(await call("run", { spec: text, route }));
  }

  async function place(route = false) {
    if (!workerReady || busy) return;
    busy = true; run.disabled = routeBtn.disabled = true;
    setStatus(route ? "pg.routing" : "pg.placing");
    const t0 = performance.now();
    try {
      const r = await runSpec(spec.value, route);
      lastResult = r; lastMs = performance.now() - t0;
      showResult(r, lastMs);
    } catch (e) {
      lastResult = { ok: false, errors: [String(e && e.message || e)] };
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
      setSpecText(shared || (exHash ? exHash.yaml : manifest.examples[0].yaml));
      if (shared) sel.selectedIndex = -1;
      else if (exHash) sel.value = exHash.key;
      worker = new Worker(new URL("../assets/pyworker.js" + v, location.href));
      worker.onmessage = e => {
        const { id, ok, result, error } = e.data;
        const p = pending.get(id);
        if (!p) return;
        pending.delete(id);
        if (ok) p.resolve(result); else p.reject(new Error(error));
      };
      worker.onerror = e => setStatus("pg.loadfail", "err", String(e.message || e));
      const info = await call("init", {
        pyodide: manifest.pyodide,
        wheelUrl: new URL(manifest.wheel + v, location.href).href,
        libUrl: new URL("kicadlib.json" + v, location.href).href,
      });
      workerReady = true;
      run.disabled = routeBtn.disabled = false;
      setStatus("pg.ready", "ok");
      exposeApi(info);
      place();
    } catch (e) {
      setStatus("pg.loadfail", "err", String(e && e.message || e));
      window.pcbsmithPlayground.error = String(e && e.message || e);
      apiResolve(window.pcbsmithPlayground);
    }
  }

  // ------------------------------------------------------------------ API for describe.js (the agent)
  let apiResolve;
  const apiReady = new Promise(r => { apiResolve = r; });
  window.pcbsmithPlayground = {
    ready: apiReady,
    lang: () => lang,
  };
  function exposeApi({ catalog, reference }) {
    const examples = Object.fromEntries(manifest.examples.map(e => [e.key, e.yaml]));
    async function show(text, route) {   // run pcbsmith on a spec; show it; resolve to the result object
      const t0 = performance.now();
      const r = await runSpec(text, route);
      lastResult = r; lastMs = performance.now() - t0;
      showResult(r, lastMs);
      return r;
    }
    Object.assign(window.pcbsmithPlayground, {
      catalog, reference, examples,
      setSpec(text) { setSpecText(text); sel.selectedIndex = -1; },
      check: text => show(text, false),
      route: text => show(text, true),    // the same, routed by the in-page grid router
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
