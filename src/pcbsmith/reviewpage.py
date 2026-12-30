"""The production review as one self-contained HTML page (``<name>-review.html``, next to the build
outputs): the board pictures and the polarity map beside the checklist, ticks kept in the browser,
and a button that saves the ticked ``<name>-review.md`` for ``pcbsmith signoff``. No network, no
external files except the renders in the same folder."""

from __future__ import annotations

import json
import time
from html import escape

from .checklist import SECTIONS, Sheet

__all__ = ["render_review_html"]

_CSS = """
:root{--bg:#f6f7f5;--card:#fff;--ink:#17211c;--mut:#5b6b62;--line:#dfe5e1;--ok:#1f9d55;--check:#2f6fd6;
--warn:#d9480f;--acc:#0f7b55}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,
"Segoe UI",Roboto,"PingFang SC","Microsoft YaHei",sans-serif}
header{padding:22px 28px 10px;background:var(--card);border-bottom:1px solid var(--line)}
h1{margin:0 0 4px;font-size:22px}h2{font-size:16px;margin:26px 0 10px;text-transform:uppercase;letter-spacing:.06em;
color:var(--mut)}.meta{color:var(--mut);font-size:13px}.meta code{font-size:12.5px;background:#eef2ef;padding:1px 5px;
border-radius:4px}
.scope{margin:14px 0 4px;padding:12px 14px;border-radius:10px;border:1px solid}
.scope.standard{background:#e9f8ef;border-color:#b7e4c7}.scope.caution{background:#fff5e6;border-color:#ffd8a8}
.scope.expert{background:#fff0f0;border-color:#ffc9c9}.scope b{display:block;margin-bottom:2px}
.scope ul{margin:6px 0 0 18px;padding:0}.scope li{margin:3px 0}
.bar{display:flex;align-items:center;gap:12px;margin:12px 0 2px}.bar .track{flex:1;height:8px;background:#e7ece9;
border-radius:9px;overflow:hidden}.bar .fill{height:100%;width:0;background:var(--acc);transition:width .2s}
main{display:grid;grid-template-columns:minmax(300px,42%) 1fr;gap:24px;padding:18px 28px 40px}
@media (max-width:980px){main{grid-template-columns:1fr}.board{position:static!important}}
.board{position:sticky;top:12px;align-self:start}.tabs{display:flex;gap:6px;margin-bottom:8px;flex-wrap:wrap}
.tabs button{border:1px solid var(--line);background:var(--card);padding:5px 11px;border-radius:7px;cursor:pointer;
font:inherit;font-size:13px}.tabs button.on{background:var(--ink);color:#fff;border-color:var(--ink)}
.view{background:#0d1f17;border-radius:12px;padding:8px;display:none}.view.on{display:block}
.view svg,.view img{width:100%;height:auto;display:block;border-radius:8px}
.legend{font-size:12.5px;color:var(--mut);margin-top:6px}.legend i{font-style:normal;font-weight:700}
.item{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:11px 14px;margin:8px 0}
.item.done{opacity:.62}.item label{display:flex;gap:10px;align-items:flex-start;cursor:pointer}
.item input{margin-top:4px;width:17px;height:17px;accent-color:var(--acc);flex:none}
.item .t{font-weight:650}.chip{display:inline-block;font-size:11px;font-weight:700;padding:1px 7px;border-radius:20px;
margin-left:6px;vertical-align:1px;color:#fff}.chip.ok{background:var(--ok)}.chip.check{background:var(--check)}
.chip.warn{background:var(--warn)}.item p{margin:4px 0 0 27px;color:#2c3a33}
.item ul{margin:6px 0 0 27px;padding-left:16px;font-size:13.5px;color:#34443c}.item li{margin:2px 0}
.item pre{margin:6px 0 0 27px;font:12.5px/1.45 ui-monospace,Menlo,Consolas,monospace;background:#f3f6f4;
padding:8px 10px;border-radius:7px;overflow:auto;white-space:pre}
.sign{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px;margin-top:22px}
.sign input[type=text]{font:inherit;padding:6px 9px;border:1px solid var(--line);border-radius:7px;width:220px}
.sign button{font:inherit;padding:7px 14px;border-radius:8px;border:0;background:var(--acc);color:#fff;cursor:pointer;
margin-left:6px}.sign code{background:#eef2ef;padding:1px 5px;border-radius:4px;font-size:13px}
.steps li{margin:4px 0}footer{color:var(--mut);font-size:12.5px;padding:0 28px 30px}
@media print{.board{position:static}.tabs,.sign button{display:none}.view{display:block!important;break-inside:avoid}
main{grid-template-columns:1fr}.item{break-inside:avoid}}
"""

_JS = """
(function(){
const KEY='pcbsmith-review:'+DATA.name+':'+DATA.fingerprint;
let st={};try{st=JSON.parse(localStorage.getItem(KEY)||'{}')}catch(e){}
for(const id in DATA.ticks){if(DATA.ticks[id]&&!(id in st))st[id]=true}
const boxes=[...document.querySelectorAll('input[data-id]')];
function save(){try{localStorage.setItem(KEY,JSON.stringify(st))}catch(e){}}
function paint(){let n=0;for(const b of boxes){b.checked=!!st[b.dataset.id];b.closest('.item').classList.toggle('done',b.checked);
if(b.checked)n++}document.getElementById('count').textContent=n+' / '+boxes.length+' checked';
document.getElementById('fill').style.width=(100*n/boxes.length)+'%'}
boxes.forEach(b=>b.addEventListener('change',()=>{st[b.dataset.id]=b.checked;save();paint()}));
document.querySelectorAll('.tabs button').forEach(t=>t.addEventListener('click',()=>{
document.querySelectorAll('.tabs button').forEach(x=>x.classList.toggle('on',x===t));
document.querySelectorAll('.view').forEach(v=>v.classList.toggle('on',v.id===t.dataset.v))}));
document.getElementById('save').addEventListener('click',()=>{
const md=DATA.md.split('\\n').map(l=>{const m=l.match(/^(\\s*- )\\[[ xX]\\](.*<!-- id:([\\w.\\-]+) -->\\s*)$/);
return m?m[1]+'['+(st[m[3]]?'x':' ')+']'+m[2]:l}).join('\\n');
const who=document.getElementById('who').value.trim();
const blob=new Blob([md+(who?'\\n<!-- reviewer: '+who.replace(/--/g,'-')+' -->\\n':'')],{type:'text/markdown'});
const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=DATA.name+'-review.md';a.click();
setTimeout(()=>URL.revokeObjectURL(a.href),1000)});
paint();
})();
"""


def _details(item) -> str:
    if not item.details:
        return ""
    if item.id == "sch.power":
        return "<pre>" + escape("\n".join(item.details)) + "</pre>"
    return "<ul>" + "".join(f"<li>{escape(d)}</li>" for d in item.details) + "</ul>"


def render_review_html(sheet: Sheet, md: str, version: str = "", report: dict | None = None,
                       polarity_svg: str = "", ticks: dict | None = None) -> str:
    rep = report or {}
    outputs = rep.get("outputs") or {}
    b = rep.get("board") or {}
    sc = sheet.scope
    flags = "".join(f"<li><b style='display:inline'>{escape(f.title)}</b> — {escape(f.detail)}</li>" for f in sc.flags)
    scope_html = (f"<div class='scope {sc.fit}'><b>{'✓ ' if sc.fit == 'standard' else 'Scope: '}"
                  f"{escape(sc.summary[:1].upper() + sc.summary[1:])}</b>" + (f"<ul>{flags}</ul>" if flags else
                  "<span>Within what pcbsmith is designed for -- still a draft until someone signs it off.</span>")
                  + "</div>")
    views, tabs = [], []
    if polarity_svg:
        tabs.append(("pol", "Polarity map"))
        views.append(f"<div class='view' id='pol'>{polarity_svg}</div>")
    for key, label in (("render_top", "Top"), ("render_bottom", "Bottom"), ("render_iso", "3D")):
        if outputs.get(key):
            tabs.append((key, label))
            views.append(f"<div class='view' id='{key}'><img src='{escape(outputs[key])}' alt='{label}'></div>")
    if views:
        views[0] = views[0].replace("class='view'", "class='view on'", 1)
    tab_html = "".join(f"<button data-v='{k}'{' class=on' if i == 0 else ''}>{escape(v)}</button>"
                       for i, (k, v) in enumerate(tabs))
    legend = ("<div class='legend'><i style='color:#ffb347'>1</i> pin 1 &nbsp; <i style='color:#ff5d8f'>K</i> "
              "cathode &nbsp; <i style='color:#7cf29a'>+</i> plus — compare with the silkscreen in KiCad and with the "
              "fab's placement preview</div>") if polarity_svg else ""
    secs = []
    for key, title in SECTIONS:
        its = [i for i in sheet.items if i.section == key]
        if not its:
            continue
        secs.append(f"<h2>{escape(title)}</h2>")
        for it in its:
            secs.append(
                f"<div class='item'><label><input type='checkbox' data-id='{escape(it.id)}'><span><span class='t'>"
                f"{escape(it.title)}</span><span class='chip {it.status}'>{it.status.upper()}</span></span></label>"
                f"<p>{escape(it.text)}</p>{_details(it)}</div>")
    steps = "".join(f"<li><b>{escape(t)}</b><ul>" + "".join(f"<li>{escape(s)}</li>" for s in lines) + "</ul></li>"
                    for t, lines in sheet.bringup)
    board_line = ""
    if b:
        board_line = (f" · {b.get('width_mm', 0):g} × {b.get('height_mm', 0):g} mm, {b.get('layers', 2)} layers, "
                      f"{escape(str(b.get('fab', 'jlcpcb')))}")
    data = {"name": sheet.name, "fingerprint": sheet.fingerprint, "md": md, "ticks": ticks or {}}
    data_js = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    c = sheet.counts()
    when = time.strftime("%Y-%m-%d %H:%M")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(sheet.name)} — production review</title><style>{_CSS}</style></head><body>
<header><h1>{escape(sheet.name)} — production review</h1>
<div class="meta">Board fingerprint <code>{escape(sheet.fingerprint)}</code> · pcbsmith {escape(version)}{board_line}
 · generated {when}</div>
{scope_html}
<div class="bar"><div class="track"><div class="fill" id="fill"></div></div><span id="count"></span>
<span class="meta">{c['warn']} need attention · {c['check']} to check · {c['ok']} passed (confirm)</span></div>
</header>
<main><section class="board"><div class="tabs">{tab_html}</div>{''.join(views)}{legend}</section>
<section><p class="meta">pcbsmith's output is a draft that passed DRC and ERC -- not a reviewed design. Check every
item in KiCad (<code>{escape(outputs.get('kicad_pro', sheet.name + '.kicad_pro'))}</code>) and tick it; ticks stay in
this browser. Rebuilding a <i>changed</i> board gives it a new fingerprint and a fresh checklist.</p>
{''.join(secs)}
<div class="sign"><b>Sign off</b><p class="meta" style="margin:4px 0 10px">When every box is ticked: save the ticked
checklist into the build folder (as <code>{escape(sheet.name)}-review.md</code>) and run
<code>pcbsmith signoff &lt;build folder&gt; --by "Your Name"</code>. It checks every item is ticked and the board is
still this one, and writes <code>{escape(sheet.name)}-signoff.json</code>.</p>
<input type="text" id="who" placeholder="Reviewer (optional)"><button id="save">Save ticked review.md</button></div>
<h2>Bring-up plan (first boards)</h2><ol class="steps">{steps}</ol>
</section></main>
<footer>Made by pcbsmith {escape(version)}. Automated checks cannot prove a circuit works: this list is what an
engineer should look at before the board is ordered.</footer>
<script>const DATA={data_js};</script><script>{_JS}</script>
</body></html>
"""
