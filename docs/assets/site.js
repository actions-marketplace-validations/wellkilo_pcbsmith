/* pcbsmith landing page: i18n, example explorer, copy buttons, small animations. No dependencies. */
(function () {
  "use strict";

  // ------------------------------------------------------------------ i18n
  // English lives in the HTML; this table holds the Chinese strings (and a few dynamic ones).
  const ZH = {
    "skip": "跳到正文",
    "nav.examples": "示例", "nav.how": "工作原理", "nav.agents": "接入 Agent", "nav.compare": "对比", "nav.faq": "常见问题",
    "nav.play": "在线试用", "cta.play": "在浏览器里试试",
    "nav.star": "Star",
    "hero.eyebrow": "开源 · MIT · KiCad 10 · 为 AI Agent 打造",
    "hero.title": "描述你的电路，<br><span class=\"grad\">拿到能直接<br>下单的电路板。</span>",
    "hero.lead": "pcbsmith 是面向 AI Agent 的开源 Text-to-PCB 引擎。写一份简短的 YAML 规格（也可以交给 Claude Code、Codex 或任何 MCP 客户端来写），就能得到自动布局、自动布线、DRC 通过的 KiCad 工程，附带原理图、Gerber、BOM 和嘉立创贴片坐标文件。",
    "cta.start": "快速开始", "cta.star": "在 GitHub 上 Star",
    "hero.drc": "DRC 0 错误", "hero.erc": "ERC 0 错误", "hero.stat": "21 个元件 · 49×36 mm · 49 秒",
    "m.routed": "个示例板 100% 布通，DRC 0 错误", "m.kicad": "个 KiCad 符号，可按引脚名连线",
    "m.lcsc": "个精选元件，嘉立创料号逐个核对", "m.mcp": "个 MCP 工具 + Claude Code Skill",
    "how.kicker": "工作原理", "how.title": "一条命令，从规格到生产文件",
    "how.sub": "无界面、结果可复现的流水线。出了问题，报告会写明具体该改什么，Agent 可以自己修改后重新构建。",
    "s1.t": "规格", "s1.d": "Agent 能稳定写对的小格式：元件、网络，以及可选的布局提示。",
    "s2.t": "校验", "s2.d": "一次列出所有问题，比如未知元件、引脚歧义、网络短路，每条都写明怎么改。",
    "s3.t": "布局", "s3.d": "接口自动朝外贴边，去耦电容贴着引脚，板子尺寸按需确定。",
    "s4.t": "布线", "s4.d": "通过自研 Specctra DSN 交给 Freerouting；细间距网络自动收窄；布不通就放大板子重试。",
    "s5.t": "检查", "s5.d": "生成 KiCad 原理图并跑 ERC，GND 铺铜，按嘉立创工艺跑 DRC，并检查原理图与 PCB 是否一致。",
    "s6.t": "产出", "s6.d": "Gerber、钻孔、BOM、CPL、原理图 PDF、STEP、3D 渲染——还有一份为这块板子生成的审查清单，签核后再下单。",
    "ex.kicker": "示例", "ex.title": "真实的规格，真实的板子",
    "ex.sub": "下面每块板都由 pcbsmith build 直接生成，没有任何手工修改。选一块，读它的规格，在 3D、顶视图（以及底视图）和自动生成的原理图之间切换。",
    "v.iso": "3D", "v.top": "顶视图", "v.bottom": "底视图", "v.sch": "原理图", "v.3d": "交互 3D", "v.case": "外壳", "ex.play": "在网页里修改", "ex.fab": "下载 Gerber + BOM + CPL", "v.loading3d": "正在加载 3D 模型…",
    "f.kicker": "为什么选 pcbsmith", "f.title": "PCB 设计里最繁琐的部分，交给它",
    "f1.t": "为 Agent 设计", "f1.d": "报错直接写明修复办法，所有命令支持 --json，MCP 构建工具会把渲染好的板子作为图片交给模型查看。",
    "f2.t": "买得到的真实元件", "f2.d": "精选元件库的料号都在立创和嘉立创上核对过；约 2.3 万个 KiCad 符号按引脚名连线（U1.TXD）；任何立创元件填个编号就能用。",
    "f3.t": "为审查而生", "f3.d": "每块板子一份量身生成的审查清单：电源树、上下拉、去耦距离、载流、极性、封装；外加范围检查、上电调试步骤，以及绑定到这块板子的签核。",
    "f4.t": "智能布局", "f4.d": "接口贴边朝外，用 near: 提示把去耦电容放到正确的引脚旁，板子尺寸紧凑；矩形、圆形、多边形板和板内开孔都支持。",
    "f5.t": "真正的自动布线", "f5.d": "Freerouting 布线，2、4 或 6 层（完整地平面），元件可双面放置，USB 差分对并行耦合并自动等长，遵守天线禁布区，支持 0.4 mm 间距 QFN 和键盘轴网格。",
    "f6.t": "附带原理图", "f6.d": "使用真实的 KiCad 符号和网络标签并跑 ERC；PCB 与原理图关联，DRC 会检查两者是否一致。",
    "f7.t": "嘉立创直接下单", "f7.d": "嘉立创格式的 Gerber 压缩包、BOM、CPL（含旋转校正），下单前还能实时查库存、按当天价格估算元件费；一行配置就能换成 PCBWay、OSH Park 或 AISLER 的规则和文件。",
    "f8.t": "随处可跑", "f8.d": "用你本机的 KiCad 9/10，或者只装 Docker 也行。Freerouting 自动下载并校验哈希，默认关闭遥测。",
    "a.kicker": "接入 Agent", "a.title": "接入你自己的 Agent",
    "a.sub": "pcbsmith 负责几何和检查，你的 Agent 负责电路设计本身。",
    "a1.d": "一步装好 Skill 和 MCP 服务器，然后直接描述你想要的板子。",
    "a1.q": "“帮我设计一块 USB-C 供电的 ESP32-C3 板子，带 BME280 传感器和两个按键。”",
    "a2.d": "支持 Claude Code、Claude Desktop、Cursor、Codex 和任何 MCP 客户端。",
    "a3.t": "任何命令行", "a3.d": "命令行本身就是接口：机器可读的报告，附带具体的修改建议。",
    "c.kicker": "对比", "c.title": "pcbsmith 的定位", "c.sub": "pcbsmith 可以和这些工具一起用，它的产出就是普通的 KiCad 工程。",
    "c.h1": "输入", "c.h2": "布局", "c.h3": "布线", "c.h4": "经过检查的生产文件", "c.h5": "无界面运行",
    "c.r1a": "YAML 规格（Agent 编写）", "c.auto": "自动", "c.r1e": "原理图 + Gerber + BOM + CPL",
    "c.r2": "KiCad MCP 服务器", "c.r2a": "对话 → 操作 GUI", "c.r2b": "Agent 逐步操作", "c.partial": "部分",
    "c.viakicad": "通过 KiCad", "c.r2f": "需要 KiCad 一直开着", "c.r3a": "代码（专用语言）", "c.manual": "手动",
    "c.r3c": "手动 / 实验性", "c.r4": "文本生成原理图的工具", "c.r4a": "提示词", "c.r4e": "仅原理图",
    "q.kicker": "快速开始", "q.title": "五分钟做出第一块板子",
    "q.sub": "需要 Python 3.10+，以及 KiCad 9/10 或 Docker 二选一。Freerouting 会自动下载，不需要 Java。",
    "q1": "安装", "q2": "初始化", "q2.h": "下载 Freerouting；有 KiCad 就用本机的，没有就拉取官方 KiCad Docker 镜像。",
    "q3": "构建", "q3.h": "把 Gerber 压缩包上传到嘉立创即可打板；需要贴片时再上传 BOM 和 CPL。",
    "faq.kicker": "常见问题", "faq.title": "大家常问的问题",
    "faq1.q": "需要安装 KiCad 吗？", "faq1.a": "不需要。只要装了 Docker，pcbsmith 就会使用官方 KiCad 镜像；如果本机装了 KiCad 9 或 10，则直接使用本机的。",
    "faq2.q": "这些板子真的能直接下单吗？", "faq2.a": "每个示例都通过了按嘉立创工艺设置的 KiCad DRC 和原理图 ERC，并附带嘉立创格式的 BOM 和 CPL。但自动检查不能证明电路设计本身正确：请逐项完成每次构建生成的审查清单（电源树、上下拉、去耦、极性、封装、贴片角度），签核之后先小批量打样——5 片，贴 2 片。",
    "faq3.q": "目前还做不了什么？", "faq3.a": "最多六层；BGA 支持到 1.0 mm 球距（四层及以上 0.8 mm），不做盘中孔。不做安规（爬电距离、隔离）、功率级、信号完整性、精密模拟和射频版图——范围检查会指出需要这些的板子。网页版用一个简单的网格布线器布线（只是预览，Freerouting 和 KiCad DRC 在命令行版里运行）。",
    "faq7.q": "能用于量产吗？", "faq7.a": "适合低风险、标准化的板子——测试治具、转接板、传感器板、MCU 载体板——定位是替你完成大部分画图和连线的生成器，而不是免审核的黑盒。每次构建都会给签核的工程师生成审查清单（pcbsmith signoff）、范围检查、上电调试步骤和 STEP 模型；走线和过孔按你声明的电流加宽，30 V 以上的网络保持 IPC-2221B 电气间隙；test_points 会加测试点，pcbsmith jig 直接写出顶针测试治具的规格，pcbsmith case 按元件的 3D 模型生成可打印的外壳；在 KiCad 里修改之后，pcbsmith fab 直接从改过的板子出生产文件和审查清单，pcbsmith diff 列出两个版本之间改了什么。在规格里或按镜像 digest 锁定版本，审查过的板子就不会再变。",
    "faq4.q": "支持哪些 Agent？", "faq4.a": "任何能执行命令行或支持 MCP 的 Agent：Claude Code、Codex、Cursor、Claude Desktop 等，并自带一个现成的 Claude Code Skill。",
    "faq5.q": "能用任意元件吗？", "faq5.a": "可以。任何 KiCad 符号和封装都能用，需要贴片时补上 LCSC 料号即可。pcbsmith parts lcsc C2040 可以实时查单个料号，pcbsmith stock 可以检查整份 BOM。",
    "faq6.q": "收费吗？", "faq6.a": "免费，MIT 协议。KiCad 和 Freerouting 以独立程序的方式调用，你做出的板子完全归你所有。",
    "end.title": "今天就做出你的第一块板子", "end.sub": "如果 pcbsmith 帮你省下了一晚上的 EDA 时间，点个 Star 能让更多创客发现它。",
    "foot.mit": "MIT 协议", "foot.built": "基于 KiCad 和 Freerouting 构建", "foot.issues": "问题反馈", "foot.changelog": "更新日志",
    "copy": "复制", "copied": "已复制",
    "st.parts": "元件", "st.board": "板子", "st.vias": "过孔", "st.track": "走线", "st.drc": "DRC 错误",
    "st.erc": "ERC 错误", "st.time": "耗时", "st.jlc": "嘉立创基础/扩展",
    "lang.btn": "EN"
  };
  const EN_DYNAMIC = {
    "copy": "Copy", "copied": "Copied",
    "st.parts": "parts", "st.board": "board", "st.vias": "vias", "st.track": "track", "st.drc": "DRC errors",
    "st.erc": "ERC errors", "st.time": "build", "st.jlc": "JLCPCB basic/extended", "lang.btn": "中文",
    "v.loading3d": "Loading the 3D model…", "v.case": "Case"
  };
  const EN = Object.assign({}, EN_DYNAMIC);
  document.querySelectorAll("[data-i18n]").forEach(el => { EN[el.dataset.i18n] = el.textContent; });
  document.querySelectorAll("[data-i18n-html]").forEach(el => { EN[el.dataset.i18nHtml] = el.innerHTML; });

  let lang = "en";
  try {
    lang = localStorage.getItem("pcbsmith-lang") || ((navigator.language || "").toLowerCase().startsWith("zh") ? "zh" : "en");
  } catch (e) { /* private mode */ }

  function t(key) { return (lang === "zh" ? ZH[key] : EN[key]) ?? EN[key] ?? key; }

  function applyLang() {
    document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
    document.querySelectorAll("[data-i18n]").forEach(el => { el.textContent = t(el.dataset.i18n); });
    document.querySelectorAll("[data-i18n-html]").forEach(el => { el.innerHTML = t(el.dataset.i18nHtml); });
    document.querySelectorAll("[data-i18n-title]").forEach(el => { el.title = t(el.dataset.i18nTitle); });
    document.getElementById("lang").textContent = t("lang.btn");
    renderExample(current, false);
  }

  document.getElementById("lang").addEventListener("click", () => {
    lang = lang === "zh" ? "en" : "zh";
    try { localStorage.setItem("pcbsmith-lang", lang); } catch (e) { /* ignore */ }
    applyLang();
  });

  // ------------------------------------------------------------------ copy buttons
  function copyText(text, btn) {
    const done = () => {
      btn.classList.add("done");
      const old = btn.title;
      btn.title = t("copied");
      setTimeout(() => { btn.classList.remove("done"); btn.title = old; }, 1400);
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done, () => fallback(text, done));
    } else {
      fallback(text, done);
    }
  }
  function fallback(text, done) {
    const ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); done(); } catch (e) { /* ignore */ }
    ta.remove();
  }
  document.querySelectorAll("[data-copy]").forEach(btn => btn.addEventListener("click", () => copyText(btn.dataset.copy, btn)));

  // ------------------------------------------------------------------ YAML highlighting
  const esc = s => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  function highlightValue(s) {
    // s is already escaped; colour refs (U1.VIN), quoted strings, numbers and punctuation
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
      if (km) {
        out = km[1] + '<span class="y-key">' + km[2] + "</span>" + km[3] + km[4] + highlightValue(km[5]);
      } else {
        out = highlightValue(out);
      }
      return out + (comment ? '<span class="y-com">' + esc(comment) + "</span>" : "");
    }).join("\n");
  }

  // ------------------------------------------------------------------ example explorer
  const examples = window.PCBSMITH_EXAMPLES || [];
  let current = 0;
  let view = "iso";
  const tabs = document.getElementById("ex-tabs");
  const codeEl = document.querySelector("#ex-code code");
  const fileEl = document.getElementById("ex-file");
  const img = document.getElementById("ex-img");
  const stage = document.getElementById("ex-stage");
  const summary = document.getElementById("ex-summary");
  const stats = document.getElementById("ex-stats");
  const segButtons = document.querySelectorAll(".seg button");

  examples.forEach((ex, i) => {
    const b = document.createElement("button");
    b.type = "button"; b.className = "tab"; b.setAttribute("role", "tab");
    b.addEventListener("click", () => { current = i; renderExample(i, true); });
    tabs.appendChild(b);
  });

  function fmtTime(s) {
    if (s < 90) return s + (lang === "zh" ? " 秒" : " s");
    const m = Math.round(s / 60);
    return lang === "zh" ? "约 " + m + " 分钟" : "~" + m + " min";
  }

  // interactive 3-D view: <model-viewer> is loaded the first time someone asks for it. Everything comes
  // from jsDelivr (the Draco decoder too -- model-viewer's default is gstatic.com, unreachable in places)
  const MV_URL = "https://cdn.jsdelivr.net/npm/@google/model-viewer@4.4.0/dist/model-viewer.min.js";
  const DRACO_URL = "https://cdn.jsdelivr.net/npm/three@0.172.0/examples/jsm/libs/draco/gltf/";
  let mvLoaded = null, mv = null, mvNote = null;
  function loadModelViewer() {
    if (!mvLoaded) {
      mvLoaded = new Promise((ok, bad) => {
        const sc = document.createElement("script");
        sc.type = "module"; sc.onerror = bad;
        sc.onload = () => customElements.whenDefined("model-viewer").then(() => {
          customElements.get("model-viewer").dracoDecoderLocation = DRACO_URL;
          ok();
        });
        sc.src = MV_URL;
        document.head.appendChild(sc);
      });
    }
    return mvLoaded;
  }
  function mvStatus(key) {
    mvNote.textContent = key ? t(key) : "";
    mvNote.hidden = !key;
  }
  function backToRender() {
    view = "iso";
    segButtons.forEach(b => b.classList.toggle("on", b.dataset.view === view));
    setImage(examples[current]);
  }
  function show3d(ex, v) {
    img.hidden = true;
    stage.classList.add("is3d");
    if (!mv) {
      mv = document.createElement("model-viewer");
      const attrs = {
        "camera-controls": "", "auto-rotate": "", "auto-rotate-delay": "0", "rotation-per-second": "18deg",
        "interaction-prompt": "none", "shadow-intensity": "0.9",
        "exposure": "0.95", "environment-image": "neutral", "touch-action": "pan-y",
      };
      for (const [k, val] of Object.entries(attrs)) mv.setAttribute(k, val);
      mv.addEventListener("click", e => e.stopPropagation());     // drag to rotate, not the lightbox
      mv.addEventListener("load", () => mvStatus(null));
      mv.addEventListener("error", () => { mvStatus(null); backToRender(); });
      mvNote = document.createElement("div");
      mvNote.className = "mv-note";
      stage.append(mv, mvNote);
    }
    mv.hidden = false;
    // a narrow (phone) stage frames the whole bounding sphere, a wide one can zoom in a little
    mv.setAttribute("camera-orbit", `-30deg 58deg ${stage.clientWidth < 560 ? 105 : 86}%`);
    mv.setAttribute("alt", ex.title[lang] + " — " + t("v." + view));
    if (mv.getAttribute("src") !== v.src) mvStatus("v.loading3d");
    loadModelViewer().then(() => { mv.setAttribute("src", v.src); }).catch(() => { mvStatus(null); backToRender(); });
  }

  function setImage(ex) {
    if ((view === "3d" || view === "case") && ex.views[view]) { show3d(ex, ex.views[view]); return; }
    img.hidden = false;
    stage.classList.remove("is3d");
    if (mv) { mv.hidden = true; mvStatus(null); }
    const v = ex.views[view] || ex.views.iso;
    stage.classList.toggle("sch", view === "sch");
    img.classList.add("fading");
    const next = new Image();
    next.onload = () => {
      img.src = v.src; img.width = v.w; img.height = v.h;
      img.alt = ex.title[lang] + " — " + t("v." + view);
      requestAnimationFrame(() => img.classList.remove("fading"));
    };
    next.src = v.src;
  }

  function renderExample(i, animate) {
    const ex = examples[i];
    if (!ex) return;
    [...tabs.children].forEach((b, j) => {
      b.textContent = examples[j].title[lang];
      b.setAttribute("aria-selected", j === i ? "true" : "false");
    });
    fileEl.textContent = "examples/" + ex.key + ".yaml";
    codeEl.innerHTML = highlightYaml(ex.spec.trimEnd());
    if (animate) document.getElementById("ex-code").scrollTop = 0;
    summary.textContent = ex.summary[lang] || ex.summary.en;
    const s = ex.stats;
    const chips = [
      ["st.parts", s.parts],
      ["st.board", s.width + "×" + s.height + " mm" + (s.layers && s.layers !== 2 ? " · " + s.layers + "L" : "")],
      ["st.vias", s.vias],
      ["st.track", Math.round(s.track) + " mm"], ["st.jlc", s.basic + " / " + s.extended],
      ["st.drc", s.drc, "ok"], ["st.erc", s.erc, "ok"], ["st.time", fmtTime(s.seconds)]
    ];
    stats.innerHTML = chips.map(([k, v, cls]) =>
      '<span class="stat ' + (cls || "") + '"><b>' + esc(String(v)) + "</b>" + esc(t(k)) + "</span>").join("");
    document.getElementById("ex-play").href = "playground/#example=" + encodeURIComponent(ex.key);
    const fab = document.getElementById("ex-fab");
    fab.hidden = !ex.fab;
    if (ex.fab) { fab.href = ex.fab; fab.setAttribute("download", ex.key + "-fab.zip"); }
    segButtons.forEach(b => { b.disabled = !ex.views[b.dataset.view]; });
    if (!ex.views[view]) view = "iso";
    segButtons.forEach(b => b.classList.toggle("on", b.dataset.view === view));
    setImage(ex);
  }

  segButtons.forEach(b => b.addEventListener("click", () => {
    if (b.disabled) return;
    view = b.dataset.view;
    segButtons.forEach(x => x.classList.toggle("on", x === b));
    setImage(examples[current]);
  }));

  document.getElementById("ex-copy").addEventListener("click", e => {
    copyText(examples[current].spec, e.currentTarget);
  });

  // ------------------------------------------------------------------ lightbox
  const lb = document.getElementById("lightbox");
  const lbImg = lb.querySelector("img");
  function openLightbox(src, alt) { lbImg.src = src; lbImg.alt = alt || ""; lb.hidden = false; }
  stage.addEventListener("click", () => { if (!img.hidden) openLightbox(img.src, img.alt); });
  document.querySelector(".hero-img").addEventListener("click", e => openLightbox(e.target.src, e.target.alt));
  lb.addEventListener("click", () => { lb.hidden = true; });
  document.addEventListener("keydown", e => { if (e.key === "Escape") lb.hidden = true; });

  // ------------------------------------------------------------------ reveal + terminal animation
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const term = document.getElementById("terminal");
  term.querySelectorAll(".t-line").forEach((ln, i) => { ln.style.animationDelay = (i === 0 ? 0 : 0.35 + i * 0.32) + "s"; });
  if ("IntersectionObserver" in window && !reduce) {
    const io = new IntersectionObserver(entries => {
      entries.forEach(en => {
        if (!en.isIntersecting) return;
        en.target.classList.add("in");
        if (en.target === term) term.classList.add("play");
        io.unobserve(en.target);
      });
    }, { threshold: 0.12 });
    document.querySelectorAll(".reveal").forEach(el => io.observe(el));
  } else {
    document.querySelectorAll(".reveal").forEach(el => el.classList.add("in"));
  }

  // ------------------------------------------------------------------ live star count
  fetch("https://api.github.com/repos/wellkilo/pcbsmith", { headers: { Accept: "application/vnd.github+json" } })
    .then(r => (r.ok ? r.json() : null))
    .then(d => {
      if (d && typeof d.stargazers_count === "number" && d.stargazers_count > 0) {
        const el = document.getElementById("stars");
        const n = d.stargazers_count;
        el.textContent = n >= 1000 ? (n / 1000).toFixed(1).replace(/\.0$/, "") + "k" : String(n);
        el.hidden = false;
      }
    })
    .catch(() => { /* offline or rate-limited: the button still works */ });

  applyLang();
})();
