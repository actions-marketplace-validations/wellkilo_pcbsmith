/* pcbsmith playground: "describe it" — Claude writes the spec, pcbsmith (in this page) checks and
   places it, Claude fixes what pcbsmith reports, until the board places cleanly.
   The API key is the visitor's own; it is kept in this browser and sent only to api.anthropic.com. */
import Anthropic from "https://esm.sh/@anthropic-ai/sdk@1.25.0";

const MODEL = "claude-opus-5-5";
const MAX_TURNS = 8;
const KEY_STORE = "pcbsmith-anthropic-key";

const $ = id => document.getElementById(id);
const ZH = {
  "d.title": "用一句话描述电路，Claude 写规格",
  "d.badge": "使用你自己的 Anthropic API Key · 只在这个页面里运行",
  "d.placeholder": "例如：USB-C 供电的 ESP32-C3 板子，带 BME280 温湿度气压传感器、两个按键和一个状态灯",
  "d.key": "Anthropic API Key（只保存在这个浏览器里）", "d.remember": "记住", "d.go": "开始设计",
  "d.stop": "停止", "d.need": "请先填写 API Key（在 console.anthropic.com 创建）。",
  "d.thinking": "Claude 正在思考…", "d.writing": "Claude 正在写规格…", "d.checking": "pcbsmith 正在检查并摆放…",
  "d.fixing": "有 {n} 个问题，Claude 正在修改…", "d.ok": "摆放成功", "d.done": "完成：",
  "d.routing": "正在浏览器里布线…", "d.routed": "浏览器布线（预览）：",
  "d.bad": "API Key 无效或没有权限。", "d.rate": "请求太频繁，请稍后再试。", "d.refusal": "这个请求被拒绝了。",
  "d.gaveup": "试了 {n} 轮还没通过，可以修改描述再试，或者直接编辑左边的规格。", "d.cost": "本次用量：{i} 输入 / {o} 输出 token",
};
const EN = {
  "d.need": "Enter your API key first (create one at console.anthropic.com).",
  "d.thinking": "Claude is thinking…", "d.writing": "Claude is writing the spec…",
  "d.checking": "pcbsmith is checking and placing it…", "d.fixing": "{n} problem(s) — Claude is fixing them…",
  "d.ok": "Placed", "d.done": "Done:", "d.bad": "The API key was rejected.", "d.rate": "Rate limited — try again in a moment.",
  "d.routing": "Routing it in your browser…", "d.routed": "Routed in the browser (a preview):",
  "d.refusal": "The request was declined.", "d.gaveup": "Still not clean after {n} rounds — refine the description, or edit the spec on the left.",
  "d.cost": "Usage: {i} input / {o} output tokens",
};
document.querySelectorAll("#describe [data-i18n]").forEach(el => { EN[el.dataset.i18n] = EN[el.dataset.i18n] ?? el.textContent; });
const t = (key, vars = {}) => {
  const lang = window.pcbsmithPlayground?.lang?.() || "en";
  let s = (lang === "zh" ? ZH[key] : EN[key]) ?? EN[key] ?? key;
  for (const [k, v] of Object.entries(vars)) s = s.replace("{" + k + "}", v);
  return s;
};

function systemPrompt(pg) {
  return `You design printed circuit boards with pcbsmith, a text-to-PCB engine. The user describes a board in
plain language; you turn it into a complete pcbsmith spec (YAML) and call the check_spec tool with it.
check_spec validates the spec and auto-places every part. Fix every error it reports, and every warning that
starts with "review:" (those mean the board would not work), and call it again with the whole corrected spec,
until it reports ok without review warnings. Then reply with a short summary (3-5 sentences):
what the board does, the main parts, and anything the user should double-check before ordering.

Rules:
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

let controller = null;

function logLine(text, cls = "") {
  const li = document.createElement("li");
  li.className = cls;
  li.textContent = text;
  $("agent-log").appendChild(li);
  li.scrollIntoView({ block: "nearest" });
  return li;
}

async function design() {
  const pg = await window.pcbsmithPlayground.ready;
  if (pg.error) { logLine(pg.error.split("\n").slice(-2).join(" "), "err"); return; }
  const prompt = $("prompt").value.trim();
  const key = $("apikey").value.trim();
  if (!prompt) return;
  if (!key) { logLine(t("d.need"), "err"); $("apikey").focus(); return; }
  try {
    if ($("remember").checked) localStorage.setItem(KEY_STORE, key);
    else { localStorage.removeItem(KEY_STORE); sessionStorage.setItem(KEY_STORE, key); }
  } catch (e) { /* storage disabled */ }

  const client = new Anthropic({ apiKey: key, dangerouslyAllowBrowser: true });
  const system = [{ type: "text", text: systemPrompt(pg), cache_control: { type: "ephemeral" } }];
  const messages = [{ role: "user", content: prompt }];
  $("agent-log").innerHTML = "";
  $("gen").hidden = true; $("stopgen").hidden = false;
  controller = new AbortController();
  let usageIn = 0, usageOut = 0, lastOk = null, lastSpec = null;
  const mm = v => +Number(v).toFixed(2);

  try {
    for (let turn = 0; turn < MAX_TURNS; turn++) {
      const thinkingLine = logLine(t("d.thinking"), "dim");
      const stream = client.beta.messages.stream({
        model: MODEL,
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
      usageIn += (message.usage.input_tokens || 0) + (message.usage.cache_read_input_tokens || 0) +
        (message.usage.cache_creation_input_tokens || 0);
      usageOut += message.usage.output_tokens || 0;
      if (!thought) thinkingLine.remove();

      if (message.stop_reason === "refusal") { logLine(t("d.refusal"), "err"); break; }
      if (message.stop_reason === "max_tokens") { logLine("max_tokens", "err"); break; }
      if (message.stop_reason === "pause_turn") { messages.push({ role: "assistant", content: message.content }); continue; }
      const calls = message.content.filter(b => b.type === "tool_use");
      if (calls.length === 0) {                  // end_turn: the summary has been streamed above
        if (lastOk) {
          logLine(`${t("d.done")} ${lastOk.name} — ${mm(lastOk.stats.width)}×${mm(lastOk.stats.height)} mm, ${lastOk.stats.parts} parts`, "ok");
          if (pg.route && lastSpec) {            // and route the final board right here
            pg.status(t("d.routing"));
            await new Promise(r => setTimeout(r, 30));
            const rr = pg.route(lastSpec);
            const ro = rr.ok && rr.stats.routing;
            if (ro) logLine(`${t("d.routed")} ${ro.routed}/${ro.total} connections, ${ro.vias} vias`, ro.routed === ro.total ? "ok" : "warn");
          }
        }
        break;
      }
      messages.push({ role: "assistant", content: message.content });
      const results = [];
      for (const call of calls) {
        const spec = call.input && typeof call.input.spec_yaml === "string" ? call.input.spec_yaml : null;
        if (call.name !== "check_spec" || spec === null) {
          results.push({ type: "tool_result", tool_use_id: call.id, is_error: true,
            content: "check_spec needs {\"spec_yaml\": \"<the complete YAML spec>\"}" });
          continue;
        }
        pg.setSpec(spec);
        pg.status(t("d.checking"));
        await new Promise(r => setTimeout(r, 20));           // let the page paint
        const r = pg.check(spec);
        if (r.ok) {
          lastOk = r;
          lastSpec = spec;
          logLine(`✓ ${t("d.ok")}: ${mm(r.stats.width)}×${mm(r.stats.height)} mm, ${r.stats.parts} parts`, "ok");
        } else {
          logLine(`✗ ${t("d.fixing", { n: r.errors.length })}`, "warn");
        }
        // design-review findings first: they are the ones that must be fixed
        const warn = [...(r.warnings || [])].sort((a, b) => (b.startsWith("review:") ? 1 : 0) - (a.startsWith("review:") ? 1 : 0));
        const brief = r.ok
          ? { ok: true, board_mm: [r.stats.width, r.stats.height], parts: r.stats.parts, layers: r.stats.layers,
              jlc_basic_extended: [r.stats.basic, r.stats.extended], warnings: warn.slice(0, 14) }
          : { ok: false, errors: r.errors, warnings: warn.slice(0, 14) };
        results.push({ type: "tool_result", tool_use_id: call.id, content: JSON.stringify(brief) });
      }
      messages.push({ role: "user", content: results });
      if (turn === MAX_TURNS - 1) logLine(t("d.gaveup", { n: MAX_TURNS }), "warn");
    }
  } catch (err) {
    if (err instanceof Anthropic.APIUserAbortError) logLine("■", "dim");
    else if (err instanceof Anthropic.AuthenticationError || err instanceof Anthropic.PermissionDeniedError) logLine(t("d.bad"), "err");
    else if (err instanceof Anthropic.RateLimitError) logLine(t("d.rate"), "err");
    else if (err instanceof Anthropic.APIError) logLine(`API ${err.status ?? ""}: ${err.message}`, "err");
    else logLine(String(err && err.message || err), "err");
  } finally {
    if (usageIn) logLine(t("d.cost", { i: usageIn.toLocaleString(), o: usageOut.toLocaleString() }), "dim");
    $("gen").hidden = false; $("stopgen").hidden = true;
    controller = null;
  }
}

$("gen").addEventListener("click", design);
$("stopgen").addEventListener("click", () => controller && controller.abort());
$("prompt").addEventListener("keydown", e => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); design(); } });
document.querySelectorAll("#describe .chip-prompt").forEach(b => b.addEventListener("click", () => {
  $("prompt").value = b.dataset.prompt; $("prompt").focus();
}));
try {
  const saved = localStorage.getItem(KEY_STORE) || sessionStorage.getItem(KEY_STORE);
  if (saved) { $("apikey").value = saved; $("remember").checked = !!localStorage.getItem(KEY_STORE); }
} catch (e) { /* storage disabled */ }
