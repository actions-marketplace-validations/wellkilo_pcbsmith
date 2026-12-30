/* pcbsmith playground: "describe it" -- a language model writes the spec, pcbsmith (running in this
   page's worker) checks and places it, the model fixes what pcbsmith reports, until the board is clean.

   Bring your own key, from any provider: Anthropic natively (official SDK, served from this site),
   or any OpenAI-compatible API (OpenAI, Gemini, DeepSeek, OpenRouter, Qwen, Kimi, Doubao, ...) or a
   local server. The key lives in this page's memory -- in this browser's storage only if the
   visitor ticks "remember" -- and is sent only to the provider picked; the page's
   Content-Security-Policy lets it connect to nothing else, all scripts here come from this site and
   Python runs in a worker that never sees the key. Or no key at all: copy the prompt into any chatbot
   and paste its answer back. */
import Anthropic from "./vendor/anthropic-sdk-1.25.0.mjs";

const MAX_TURNS = 8;

/* Providers whose APIs answer calls from a web page (CORS checked). Model names change often, so
   OpenAI-compatible providers list theirs (GET /models) and the visitor picks; `model` is only a
   long-lived default. Keep the hosts in sync with the CSP in playground/index.html. */
const PROVIDERS = [
  { id: "anthropic", name: "Anthropic (Claude)", kind: "anthropic", model: "claude-opus-5-5",
    models: ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"], keys: "https://console.anthropic.com/settings/keys" },
  { id: "openai", name: "OpenAI", kind: "openai", base: "https://api.openai.com/v1", keys: "https://platform.openai.com/api-keys" },
  { id: "gemini", name: "Google Gemini", kind: "openai", base: "https://generativelanguage.googleapis.com/v1beta/openai",
    keys: "https://aistudio.google.com/apikey" },
  { id: "deepseek", name: "DeepSeek", kind: "openai", base: "https://api.deepseek.com", model: "deepseek-chat",
    keys: "https://platform.deepseek.com/api_keys" },
  { id: "openrouter", name: "OpenRouter (hundreds of models)", kind: "openai", base: "https://openrouter.ai/api/v1",
    keys: "https://openrouter.ai/keys" },
  { id: "qwen", name: "Qwen 通义千问 (DashScope, China)", kind: "openai", base: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    model: "qwen-plus", keys: "https://bailian.console.aliyun.com/" },
  { id: "qwen-intl", name: "Qwen (DashScope, international)", kind: "openai",
    base: "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", model: "qwen-plus", keys: "https://modelstudio.console.alibabacloud.com/" },
  { id: "kimi", name: "Kimi (Moonshot, China)", kind: "openai", base: "https://api.moonshot.cn/v1",
    keys: "https://platform.moonshot.cn/console/api-keys" },
  { id: "kimi-intl", name: "Kimi (Moonshot, international)", kind: "openai", base: "https://api.moonshot.ai/v1",
    keys: "https://platform.moonshot.ai/console/api-keys" },
  { id: "doubao", name: "Doubao 豆包 (Volcengine Ark)", kind: "openai", base: "https://ark.cn-beijing.volces.com/api/v3",
    keys: "https://console.volcengine.com/ark" },
  { id: "siliconflow", name: "SiliconFlow 硅基流动", kind: "openai", base: "https://api.siliconflow.cn/v1",
    keys: "https://cloud.siliconflow.cn/account/ak" },
  { id: "groq", name: "Groq", kind: "openai", base: "https://api.groq.com/openai/v1", keys: "https://console.groq.com/keys" },
  { id: "mistral", name: "Mistral", kind: "openai", base: "https://api.mistral.ai/v1", keys: "https://console.mistral.ai/api-keys" },
  { id: "xai", name: "xAI (Grok)", kind: "openai", base: "https://api.x.ai/v1", keys: "https://console.x.ai/" },
  { id: "together", name: "Together AI", kind: "openai", base: "https://api.together.xyz/v1",
    keys: "https://api.together.ai/settings/api-keys" },
  { id: "local", name: "Local server (Ollama, LM Studio, ...)", kind: "openai", base: "http://localhost:11434/v1",
    local: true, keys: "https://github.com/ollama/ollama/blob/main/docs/faq.md#how-can-i-allow-additional-web-origins-to-access-ollama" },
];
const byId = Object.fromEntries(PROVIDERS.map(p => [p.id, p]));
// models that do not chat (OpenAI-compatible /models lists everything)
const NOT_CHAT = /embed|whisper|tts|dall-?e|image|audio|moderation|realtime|transcri|rerank|guard|sora|clip|bge|diffusion|flux|vision-preview|search-preview|computer-use|ocr|speech/i;

const $ = id => document.getElementById(id);
const ZH = {
  "d.title": "用一句话描述电路，AI 来写规格", "d.badge": "自带任意服务商的 Key，或者不用 Key · 只在这个页面里运行",
  "d.placeholder": "例如：USB-C 供电的 ESP32-C3 板子，带 BME280 温湿度气压传感器、两个按键和一个状态灯",
  "d.provider": "服务商", "d.model": "模型", "d.base": "服务器地址",
  "d.key": "API Key（只在这个浏览器里）", "d.keylocal": "API Key（本地服务器通常不需要）",
  "d.remember": "在这台设备上记住", "d.forget": "删除 Key", "d.getkey": "获取 Key ↗", "d.go": "开始设计",
  "d.stop": "停止", "d.need": "请先填写 API Key。", "d.needmodel": "请先选一个模型。",
  "d.note": "Key 只会发给你选的服务商，不经过任何 pcbsmith 服务器（本来就没有服务器）；默认只留在页面内存里，勾选“记住”才存进这个浏览器，点“删除 Key”立即清除。页面脚本全部来自本站，Python 在隔离的 Worker 里运行、拿不到 Key，内容安全策略只允许页面连接列出的服务商。建议给这里单独建一个设了额度上限的 Key。",
  "d.nokey": "没有 API Key？用任何聊天机器人（ChatGPT、Claude、Kimi、豆包、DeepSeek……）",
  "d.nokey1": "先在上面写好描述，然后复制提示词，粘贴给聊天机器人。", "d.copyprompt": "复制提示词",
  "d.nokey2": "把它回复的内容整段粘贴到这里：", "d.usepaste": "检查并摆放", "d.copyfix": "复制修改意见",
  "d.copied": "已复制，去粘贴给聊天机器人吧", "d.noyaml": "粘贴的内容里没找到 ```yaml 代码块。",
  "d.fixcopied": "修改意见已复制：粘贴给聊天机器人，再把新回复贴回这里。",
  "d.thinking": "模型正在思考…", "d.writing": "正在写规格…", "d.checking": "pcbsmith 正在检查并摆放…",
  "d.fixing": "有 {n} 个问题，正在修改…", "d.ok": "摆放成功", "d.done": "完成：",
  "d.routing": "正在浏览器里布线…", "d.routed": "浏览器布线（预览）：",
  "d.bad": "API Key 无效或没有权限。", "d.rate": "请求太频繁或额度用完，请稍后再试。", "d.refusal": "这个请求被拒绝了。",
  "d.model404": "这个服务商没有这个模型，请换一个。", "d.net": "连不上服务商（网络问题，或本地服务器没有允许本站跨域访问）。",
  "d.models": "已载入 {n} 个模型", "d.gaveup": "试了 {n} 轮还没通过，可以修改描述再试，或者直接编辑左边的规格。",
  "d.cost": "本次用量：{i} 输入 / {o} 输出 token", "d.truncated": "回复被截断了（输出长度上限），换个模型或简化描述再试。",
};
const EN = {
  "d.key": "API key (stays in this browser)", "d.keylocal": "API key (local servers usually need none)",
  "d.need": "Enter an API key first.", "d.needmodel": "Pick a model first.",
  "d.copied": "Copied: paste it into the chatbot", "d.noyaml": "No ```yaml block found in what you pasted.",
  "d.fixcopied": "Fix-up message copied: paste it into the chatbot, then paste its new answer here.",
  "d.thinking": "The model is thinking…", "d.writing": "Writing the spec…",
  "d.checking": "pcbsmith is checking and placing it…", "d.fixing": "{n} problem(s) — fixing them…",
  "d.ok": "Placed", "d.done": "Done:", "d.routing": "Routing it in your browser…", "d.routed": "Routed in the browser (a preview):",
  "d.bad": "The API key was rejected.", "d.rate": "Rate limited or out of credit — try again in a moment.",
  "d.refusal": "The request was declined.", "d.model404": "This provider has no such model — pick another.",
  "d.net": "Could not reach the provider (network, or a local server that does not allow this site — CORS).",
  "d.models": "{n} models loaded", "d.gaveup": "Still not clean after {n} rounds — refine the description, or edit the spec on the left.",
  "d.cost": "Usage: {i} input / {o} output tokens", "d.truncated": "The reply was cut off (output limit) — try another model or a simpler request.",
};
document.querySelectorAll("#describe [data-i18n]").forEach(el => { EN[el.dataset.i18n] = EN[el.dataset.i18n] ?? el.textContent; });
document.querySelectorAll("#describe [data-i18n-ph]").forEach(el => { EN[el.dataset.i18nPh] = EN[el.dataset.i18nPh] ?? el.placeholder; });
const t = (key, vars = {}) => {
  const lang = window.pcbsmithPlayground?.lang?.() || "en";
  let s = (lang === "zh" ? ZH[key] : EN[key]) ?? EN[key] ?? key;
  for (const [k, v] of Object.entries(vars)) s = s.replace("{" + k + "}", v);
  return s;
};

// ---------------------------------------------------------------------------- prompts
function rules(pg) {
  return `Rules:
- Use only the curated parts listed below ("part: <key>") with their pin names; this page has no others.
- Follow each part's notes: decoupling capacitors (one 100nF per power pin, near: REF.PIN), pull-ups,
  USB-C CC resistors, regulator input/output capacitors.
- Put connectors and antenna modules on a board edge (edge: left|right|top|bottom). Omit board.size so
  pcbsmith picks the size.
- Name nets clearly (VBUS, 3V3, GND, SDA, SCL, ...). Each REF.PIN appears in at most one net.
- Keep it practical: the smallest correct circuit that does what was asked. Prefer 2 layers unless the
  user asks for 4 or 6, or for USB high-speed / RF work.
- If the request cannot be built from these parts, build the closest useful board and say what is missing.

<spec_reference>
${pg.reference}
</spec_reference>

<curated_parts>
${pg.catalog}
</curated_parts>

<example_spec>
${pg.examples["esp32c3-weather"]}
</example_spec>`;
}

function toolPrompt(pg) {          // Anthropic: the check is a tool the model calls
  return `You design printed circuit boards with pcbsmith, a text-to-PCB engine. The user describes a board in
plain language; you turn it into a complete pcbsmith spec (YAML) and call the check_spec tool with it.
check_spec validates the spec and auto-places every part. Fix every error it reports, and every warning that
starts with "review:" (those mean the board would not work), and call it again with the whole corrected spec,
until it reports ok without review warnings. Then reply with a short summary (3-5 sentences):
what the board does, the main parts, and anything the user should double-check before ordering.

${rules(pg)}`;
}

function textPrompt(pg) {          // any chat model: the spec travels in a yaml block
  return `You design printed circuit boards with pcbsmith, a text-to-PCB engine. The user describes a board in
plain language; you turn it into a complete pcbsmith spec. Reply with the whole spec in ONE fenced
\`\`\`yaml block (no other code blocks). The spec is then checked by pcbsmith, which validates it and
auto-places every part, and the result comes back to you as a message starting with "pcbsmith check".
Fix every error it reports, and every warning that starts with "review:" (those mean the board would not
work), and reply again with the WHOLE corrected spec in one \`\`\`yaml block. When the check says the spec
is clean, reply with a short summary (3-5 sentences) and NO yaml block: what the board does, the main
parts, and anything to double-check before ordering.

${rules(pg)}`;
}

const TOOLS = [{
  name: "check_spec",
  description: "Validate a complete pcbsmith spec (YAML text) and auto-place its parts. Returns ok with the " +
    "board size and part count, or the list of errors to fix (and warnings worth reading). Always pass the " +
    "whole spec, not a diff.",
  eager_input_streaming: true,
  input_schema: {
    type: "object",
    properties: { spec_yaml: { type: "string", description: "The complete pcbsmith spec in YAML." } },
    required: ["spec_yaml"],
  },
}];

/* The spec streams in as partial JSON ({"spec_yaml": "name: ...\n..."); pull the string out as it grows. */
function partialSpec(json) {
  const m = json.match(/"spec_yaml"\s*:\s*"/);
  if (!m) return null;
  let out = "", i = m.index + m[0].length;
  while (i < json.length) {
    const c = json[i];
    if (c === "\\") {
      const n = json[i + 1];
      if (n === undefined) break;
      if (n === "n") out += "\n"; else if (n === "t") out += "\t"; else if (n === "r") out += "";
      else if (n === "u") { if (i + 5 >= json.length) break; out += String.fromCharCode(parseInt(json.slice(i + 2, i + 6), 16)); i += 4; }
      else out += n;
      i += 2;
      continue;
    }
    if (c === '"') break;
    out += c;
    i++;
  }
  return out;
}

/* Text replies: drop <think> blocks some reasoning models inline, find the yaml block (or the part
   of one written so far). */
const stripThink = text => text.replace(/<think>[\s\S]*?(<\/think>|$)/g, "");
function yamlBlock(text, partial = false) {
  const plain = stripThink(text);
  const blocks = [...plain.matchAll(/```(?:ya?ml)?[ \t]*\n([\s\S]*?)```/g)].map(m => m[1]);
  const full = blocks.filter(b => /\bparts\s*:/.test(b)).sort((a, b) => b.length - a.length)[0];
  if (full || !partial) return full || null;
  const open = plain.match(/```(?:ya?ml)[ \t]*\n([\s\S]*)$/);
  return open ? open[1] : null;
}

function brief(r) {                // what goes back to the model after a check
  // design-review findings first: they are the ones that must be fixed
  const warn = [...(r.warnings || [])].sort((a, b) => (b.startsWith("review:") ? 1 : 0) - (a.startsWith("review:") ? 1 : 0));
  return r.ok
    ? { ok: true, board_mm: [r.stats.width, r.stats.height], parts: r.stats.parts, layers: r.stats.layers,
        jlc_basic_extended: [r.stats.basic, r.stats.extended], warnings: warn.slice(0, 14) }
    : { ok: false, errors: r.errors, warnings: warn.slice(0, 14) };
}
const isClean = r => r.ok && !(r.warnings || []).some(w => w.startsWith("review:"));
function checkMessage(r) {
  return `pcbsmith check: ${JSON.stringify(brief(r))}\n` + (isClean(r)
    ? "The spec is clean. Reply with the short summary now, without a yaml block."
    : "Fix every error and every \"review:\" warning and reply with the complete corrected spec in one ```yaml block.");
}

// ---------------------------------------------------------------------------- key + settings
const store = {                    // the key: page memory, plus localStorage only when "remember" is ticked
  get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* storage off */ } },
  del(k) { try { localStorage.removeItem(k); } catch (e) { /* storage off */ } },
};
const memKeys = {};
const provider = () => byId[$("provider").value] || PROVIDERS[0];
const baseUrl = p => (p.local ? ($("baseurl").value.trim() || p.base) : p.base).replace(/\/+$/, "");
let modelsFor = "";

function loadSettings() {
  const p = provider();
  $("apikey").value = memKeys[p.id] ?? store.get("pcbsmith-key:" + p.id) ?? "";
  $("remember").checked = !!store.get("pcbsmith-key:" + p.id);
  $("model").value = store.get("pcbsmith-model:" + p.id) || p.model || "";
  $("baseurl").value = store.get("pcbsmith-base:" + p.id) || (p.local ? p.base : "");
  $("baseurl-field").hidden = !p.local;
  $("keylink").href = p.keys;
  $("apikey").placeholder = t(p.local ? "d.keylocal" : "d.key");
  const list = $("model-list");
  list.innerHTML = "";
  (p.models || []).forEach(m => { const o = document.createElement("option"); o.value = m; list.appendChild(o); });
  modelsFor = "";
  if (!p.local) fetchModels();     // a local server is asked once its address is confirmed
}

function saveKey() {
  const p = provider(), key = $("apikey").value.trim();
  memKeys[p.id] = key;
  if ($("remember").checked && key) store.set("pcbsmith-key:" + p.id, key);
  else store.del("pcbsmith-key:" + p.id);
}

async function fetchModels() {     // fill the model list from the provider (OpenAI-compatible GET /models)
  const p = provider(), key = $("apikey").value.trim();
  if (p.kind !== "openai" || (!key && !p.local)) return;
  const tag = p.id + "|" + baseUrl(p) + "|" + key.length + key.slice(-4);
  if (tag === modelsFor) return;
  modelsFor = tag;
  try {
    const res = await fetch(baseUrl(p) + "/models", { headers: key ? { Authorization: "Bearer " + key } : {} });
    if (!res.ok) return;
    const data = await res.json();
    const ids = (data.data || data.models || []).map(m => m.id || m.name).filter(id => id && !NOT_CHAT.test(id)).sort();
    if (!ids.length || provider().id !== p.id) return;
    const list = $("model-list");
    list.innerHTML = "";
    ids.forEach(m => { const o = document.createElement("option"); o.value = m; list.appendChild(o); });
    if (!$("model").value && ids.includes(p.model)) $("model").value = p.model;
    $("model").title = t("d.models", { n: ids.length });
  } catch (e) { /* the list is a convenience; typing a model name works too */ }
}

// ---------------------------------------------------------------------------- the agent loop
let controller = null;

function logLine(text, cls = "") {
  const li = document.createElement("li");
  li.className = cls;
  li.textContent = text;
  $("agent-log").appendChild(li);
  li.scrollIntoView({ block: "nearest" });
  return li;
}
const mm = v => +Number(v).toFixed(2);

function explain(err, p) {         // provider errors in plain words
  const status = err && (err.status || err.statusCode);
  if (status === 401 || status === 403) return t("d.bad");
  if (status === 429 || status === 402) return t("d.rate");
  if (status === 404) return t("d.model404");
  if (err instanceof TypeError || (err && err.name === "APIConnectionError")) return t("d.net") + ` (${p.name})`;
  return String((err && (err.providerMessage || err.message)) || err).slice(0, 300);
}

async function design() {
  const pg = await window.pcbsmithPlayground.ready;
  if (pg.error) { logLine(pg.error.split("\n").slice(-2).join(" "), "err"); return; }
  const prompt = $("prompt").value.trim();
  const p = provider(), key = $("apikey").value.trim(), model = $("model").value.trim();
  if (!prompt) { $("prompt").focus(); return; }
  if (!key && !p.local) { logLine(t("d.need"), "err"); $("apikey").focus(); return; }
  if (!model) { logLine(t("d.needmodel"), "err"); $("model").focus(); return; }
  saveKey();
  store.set("pcbsmith-provider", p.id);
  store.set("pcbsmith-model:" + p.id, model);
  if (p.local) store.set("pcbsmith-base:" + p.id, baseUrl(p));

  $("agent-log").innerHTML = "";
  $("gen").hidden = true; $("stopgen").hidden = false;
  controller = new AbortController();
  const state = { usageIn: 0, usageOut: 0, lastOk: null, lastSpec: null };
  try {
    if (p.kind === "anthropic") await anthropicLoop(pg, key, model, prompt, state);
    else await openaiLoop(pg, p, key, model, prompt, state);
    if (state.lastOk) {
      logLine(`${t("d.done")} ${state.lastOk.name} — ${mm(state.lastOk.stats.width)}×${mm(state.lastOk.stats.height)} mm, ` +
              `${state.lastOk.stats.parts} parts`, "ok");
      await routeIt(pg, state.lastSpec);
    }
  } catch (err) {
    if (err && err.name === "AbortError") logLine("■", "dim");
    else logLine(explain(err, p), "err");
  } finally {
    if (state.usageIn || state.usageOut) logLine(t("d.cost", { i: state.usageIn, o: state.usageOut }), "dim");
    $("gen").hidden = false; $("stopgen").hidden = true;
    controller = null;
  }
}

async function routeIt(pg, spec) {  // and route the final board right here
  if (!pg.route || !spec) return;
  pg.status(t("d.routing"));
  const rr = await pg.route(spec);
  const ro = rr.ok && rr.stats.routing;
  if (ro) logLine(`${t("d.routed")} ${ro.routed}/${ro.total} connections, ${ro.vias} vias`, ro.routed === ro.total ? "ok" : "warn");
}

async function runCheck(pg, spec, state) {
  pg.setSpec(spec);
  pg.status(t("d.checking"));
  const r = await pg.check(spec);
  if (r.ok) {
    state.lastOk = r; state.lastSpec = spec;
    logLine(`✓ ${t("d.ok")}: ${mm(r.stats.width)}×${mm(r.stats.height)} mm, ${r.stats.parts} parts`, "ok");
  } else {
    logLine(`✗ ${t("d.fixing", { n: r.errors.length })}`, "warn");
  }
  return r;
}

async function anthropicLoop(pg, key, model, prompt, state) {
  const client = new Anthropic({ apiKey: key, dangerouslyAllowBrowser: true });
  const system = [{ type: "text", text: toolPrompt(pg), cache_control: { type: "ephemeral" } }];
  const messages = [{ role: "user", content: prompt }];
  for (let turn = 0; turn < MAX_TURNS; turn++) {
    const thinkingLine = logLine(t("d.thinking"), "dim");
    const stream = client.beta.messages.stream({
      model,
      max_tokens: 64000,
      betas: ["server-side-fallback-2026-07-01"],
      fallbacks: "default",
      thinking: { type: "adaptive", display: "summarized" },
      output_config: { effort: "medium" },
      system,
      tools: TOOLS,
      messages,
    }, { signal: controller.signal });

    const partial = {};
    let textLine = null, thought = "";
    for await (const event of stream) {
      if (event.type === "content_block_delta") {
        const d = event.delta;
        if (d.type === "thinking_delta") {
          thought += d.thinking;
          const last = thought.trim().split("\n").filter(Boolean).pop() || "";
          thinkingLine.textContent = "💭 " + last.slice(0, 220);
        } else if (d.type === "text_delta") {
          textLine = textLine || logLine("", "say");
          textLine.textContent += d.text;
        } else if (d.type === "input_json_delta") {
          partial[event.index] = (partial[event.index] || "") + d.partial_json;
          const specText = partialSpec(partial[event.index]);
          if (specText) { pg.setSpec(specText); pg.status(t("d.writing")); }
        }
      }
    }
    const message = await stream.finalMessage();
    state.usageIn += (message.usage.input_tokens || 0) + (message.usage.cache_read_input_tokens || 0) +
      (message.usage.cache_creation_input_tokens || 0);
    state.usageOut += message.usage.output_tokens || 0;
    if (!thought) thinkingLine.remove();

    if (message.stop_reason === "refusal") { logLine(t("d.refusal"), "err"); return; }
    if (message.stop_reason === "max_tokens") { logLine(t("d.truncated"), "err"); return; }
    if (message.stop_reason === "pause_turn") { messages.push({ role: "assistant", content: message.content }); continue; }
    const calls = message.content.filter(b => b.type === "tool_use");
    if (calls.length === 0) return;               // end_turn: the summary has been streamed above
    messages.push({ role: "assistant", content: message.content });
    const results = [];
    for (const call of calls) {
      const spec = call.input && typeof call.input.spec_yaml === "string" ? call.input.spec_yaml : null;
      if (call.name !== "check_spec" || spec === null) {
        results.push({ type: "tool_result", tool_use_id: call.id, is_error: true,
          content: "check_spec needs {\"spec_yaml\": \"<the complete YAML spec>\"}" });
        continue;
      }
      const r = await runCheck(pg, spec, state);
      results.push({ type: "tool_result", tool_use_id: call.id, content: JSON.stringify(brief(r)) });
    }
    messages.push({ role: "user", content: results });
    if (turn === MAX_TURNS - 1) logLine(t("d.gaveup", { n: MAX_TURNS }), "warn");
  }
}

/* OpenAI-compatible chat completions, streamed (server-sent events). Only Authorization and
   Content-Type are sent: extra headers break the CORS preflight of several providers. */
async function chat(p, key, model, messages, onDelta) {
  const headers = { "Content-Type": "application/json" };
  if (key) headers.Authorization = "Bearer " + key;
  const res = await fetch(baseUrl(p) + "/chat/completions", {
    method: "POST", headers, signal: controller.signal,
    body: JSON.stringify({ model, messages, stream: true }),
  });
  if (!res.ok) {
    let body = "";
    try { body = await res.text(); } catch (e) { /* ignore */ }
    const err = new Error(`HTTP ${res.status}`);
    err.status = res.status;
    try {
      const j = JSON.parse(body);
      const m = (j.error && (j.error.message || j.error)) || j.message || body;
      err.providerMessage = typeof m === "string" ? m : JSON.stringify(m);
    } catch (e) { err.providerMessage = body || err.message; }
    throw err;
  }
  const reader = res.body.getReader(), decoder = new TextDecoder();
  let buf = "", text = "", reasoning = "", finish = null, usage = null;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let nl;
    while ((nl = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, nl).trim();
      buf = buf.slice(nl + 1);
      if (!line.startsWith("data:")) continue;
      const data = line.slice(5).trim();
      if (data === "[DONE]") continue;
      let j;
      try { j = JSON.parse(data); } catch (e) { continue; }
      if (j.error) {
        const err = new Error(j.error.message || JSON.stringify(j.error));
        err.providerMessage = err.message;
        throw err;
      }
      if (j.usage) usage = j.usage;
      const ch = j.choices && j.choices[0];
      if (!ch) continue;
      const d = ch.delta || {};
      const r = d.reasoning_content || d.reasoning;
      if (r) { reasoning += r; onDelta({ reasoning }); }
      if (d.content) { text += d.content; onDelta({ text }); }
      if (ch.finish_reason) finish = ch.finish_reason;
    }
  }
  return { text, reasoning, finish, usage };
}

async function openaiLoop(pg, p, key, model, prompt, state) {
  const messages = [{ role: "system", content: textPrompt(pg) }, { role: "user", content: prompt }];
  for (let turn = 0; turn < MAX_TURNS; turn++) {
    const thinkingLine = logLine(t("d.thinking"), "dim");
    let textLine = null;
    const reply = await chat(p, key, model, messages, ({ text, reasoning }) => {
      if (reasoning !== undefined) {
        const last = reasoning.trim().split("\n").filter(Boolean).pop() || "";
        thinkingLine.textContent = "💭 " + last.slice(0, 220);
        return;
      }
      const spec = yamlBlock(text, true);
      if (spec) { pg.setSpec(spec); pg.status(t("d.writing")); }
      const prose = stripThink(text).replace(/```[\s\S]*?(```|$)/g, "").trim();   // what is said around the spec
      if (prose) {
        textLine = textLine || logLine("", "say");
        textLine.textContent = prose;
      }
    });
    if (reply.usage) {
      state.usageIn += reply.usage.prompt_tokens || reply.usage.input_tokens || 0;
      state.usageOut += reply.usage.completion_tokens || reply.usage.output_tokens || 0;
    }
    if (!reply.reasoning) thinkingLine.remove();
    messages.push({ role: "assistant", content: reply.text });
    const spec = yamlBlock(reply.text);
    if (!spec) {
      if (reply.finish === "length") logLine(t("d.truncated"), "err");
      return;                                       // no spec: the summary, done
    }
    const r = await runCheck(pg, spec, state);
    messages.push({ role: "user", content: checkMessage(r) });
    if (turn === MAX_TURNS - 1) logLine(t("d.gaveup", { n: MAX_TURNS }), "warn");
  }
}

// ---------------------------------------------------------------------------- no key: any chatbot
let pasteCheck = null;
async function copyPrompt() {
  const pg = await window.pcbsmithPlayground.ready;
  if (pg.error) return;
  const want = $("prompt").value.trim() || "(describe the board here)";
  const text = textPrompt(pg) + `\n\n---\n\nThe board I want: ${want}\n\nReply with the complete spec in one \`\`\`yaml block.`;
  await navigator.clipboard.writeText(text);
  logLine(t("d.copied"), "ok");
}
async function usePaste() {
  const pg = await window.pcbsmithPlayground.ready;
  if (pg.error) return;
  const pasted = $("paste").value;
  const spec = yamlBlock(pasted) || (/\bparts\s*:/.test(pasted) ? pasted : null);
  if (!spec) { logLine(t("d.noyaml"), "err"); return; }
  const r = await runCheck(pg, spec, { lastOk: null, lastSpec: null });
  pasteCheck = r;
  $("copyfix").hidden = isClean(r);
  if (isClean(r)) await routeIt(pg, spec);
}
async function copyFix() {
  if (!pasteCheck) return;
  await navigator.clipboard.writeText(checkMessage(pasteCheck));
  logLine(t("d.fixcopied"), "ok");
}

// ---------------------------------------------------------------------------- wiring
(function setup() {
  const sel = $("provider");
  PROVIDERS.forEach(p => { const o = document.createElement("option"); o.value = p.id; o.textContent = p.name; sel.appendChild(o); });
  // an Anthropic key saved by the earlier version of this page: keep it remembered under the new name
  const old = store.get("pcbsmith-anthropic-key");
  if (old) { store.set("pcbsmith-key:anthropic", old); store.del("pcbsmith-anthropic-key"); }
  try { sessionStorage.removeItem("pcbsmith-anthropic-key"); } catch (e) { /* ignore */ }
  const last = store.get("pcbsmith-provider");
  sel.value = last && byId[last] ? last : "anthropic";
  loadSettings();
  sel.addEventListener("change", () => { store.set("pcbsmith-provider", sel.value); loadSettings(); });
  $("apikey").addEventListener("change", () => { saveKey(); fetchModels(); });
  $("baseurl").addEventListener("change", () => { modelsFor = ""; fetchModels(); });
  $("remember").addEventListener("change", saveKey);
  $("forget").addEventListener("click", () => {
    const p = provider();
    delete memKeys[p.id];
    store.del("pcbsmith-key:" + p.id);
    $("apikey").value = ""; $("remember").checked = false;
  });
  $("gen").addEventListener("click", design);
  $("stopgen").addEventListener("click", () => controller && controller.abort());
  $("prompt").addEventListener("keydown", e => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); design(); } });
  document.querySelectorAll("#describe .chip-prompt").forEach(b => b.addEventListener("click", () => {
    $("prompt").value = b.dataset.prompt; $("prompt").focus();
  }));
  document.addEventListener("pcbsmith-lang", () => { $("apikey").placeholder = t(provider().local ? "d.keylocal" : "d.key"); });
  $("copyprompt").addEventListener("click", copyPrompt);
  $("usepaste").addEventListener("click", usePaste);
  $("copyfix").addEventListener("click", copyFix);
})();
