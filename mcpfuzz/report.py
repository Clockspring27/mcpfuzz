"""Single-file interactive HTML scorecard (no network, no external assets)."""
from __future__ import annotations

import json

_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>mcpfuzz reliability scorecard</title>
<style>
:root{
  --bg:#eef0f3; --panel:#fbfbfc; --ink:#18202b; --muted:#5c6776; --line:#d5d9e0;
  --pass:#2a8f6d; --warn:#c48a00; --fail:#c9372c; --skip:#a8b0bc; --accent:#2f4bd6;
  --pass-bg:#e1f2ec; --warn-bg:#faf0d2; --fail-bg:#f9e1de; --code:#f1f3f6;
  --serif:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif;
  --sans:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  --mono:ui-monospace,"SF Mono",Menlo,Consolas,monospace;
}
@media (prefers-color-scheme:dark){
  :root{--bg:#111519; --panel:#191f26; --ink:#e6eaf0; --muted:#98a3b3; --line:#2b3440;
  --pass:#47c29b; --warn:#e0b030; --fail:#f0685c; --skip:#55606e; --accent:#8da0ff;
  --pass-bg:#173128; --warn-bg:#3a3012; --fail-bg:#3d1b19; --code:#10151a;}
}
*{box-sizing:border-box}
html{color-scheme:light dark}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 var(--sans)}
main{max-width:1080px;margin:0 auto;padding:40px 20px 80px}
h1,h2{font-family:var(--serif);font-weight:600;letter-spacing:-.01em;margin:0}
h2{font-size:22px;margin:48px 0 14px}
a{color:var(--accent)}
code,pre{font-family:var(--mono);font-size:12.5px}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.muted{color:var(--muted)}
.head{display:grid;grid-template-columns:auto 1fr;gap:32px;align-items:center}
.grade{font:600 112px/0.9 var(--serif);min-width:110px}
.grade small{display:block;font:500 14px var(--sans);color:var(--muted);margin-top:10px;letter-spacing:0}
.head h1{font-size:30px}
.head .target{font:13px var(--mono);color:var(--muted);word-break:break-all;margin:4px 0 14px}
.tally{display:flex;flex-wrap:wrap;gap:8px 22px}
.tally b{font-size:20px;font-variant-numeric:tabular-nums}
.tally span{display:block;font-size:12px;color:var(--muted)}
.tally .f b{color:var(--fail)} .tally .w b{color:var(--warn)} .tally .p b{color:var(--pass)}
.banner{margin-top:16px;padding:10px 14px;border-left:4px solid var(--accent);background:var(--panel);font-size:14px}
.pill{display:inline-block;padding:1px 8px;border-radius:99px;font:600 11.5px var(--sans);border:1px solid currentColor}
.pill.pass{color:var(--pass);background:var(--pass-bg)} .pill.warn{color:var(--warn);background:var(--warn-bg)}
.pill.fail{color:var(--fail);background:var(--fail-bg)} .pill.skip{color:var(--skip)}
.sev-critical{color:#fff;background:var(--fail);border-color:var(--fail)}
.sev-high{color:var(--fail);background:var(--fail-bg)} .sev-medium{color:var(--warn);background:var(--warn-bg)}
.sev-low{color:var(--muted);background:transparent}
.finding{background:var(--panel);border:1px solid var(--line);border-left:5px solid var(--fail);padding:16px 18px;margin:12px 0}
.finding.warn{border-left-color:var(--warn)}
.finding h3{margin:0 0 4px;font:600 16px var(--sans);display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.finding .tool{font:600 13px var(--mono)}
.finding p{margin:4px 0 10px}
pre{background:var(--code);border:1px solid var(--line);padding:10px 12px;margin:8px 0;overflow:auto;white-space:pre-wrap;word-break:break-word;max-height:260px}
.repro-head{display:flex;justify-content:space-between;align-items:center;font-size:12px;color:var(--muted)}
button{font:inherit;cursor:pointer;color:var(--ink);background:var(--panel);border:1px solid var(--line);padding:3px 10px;border-radius:4px}
button:hover{border-color:var(--accent)}
.tools{border-top:1px solid var(--line)}
.trow{display:grid;grid-template-columns:200px 70px 1fr;gap:6px 18px;align-items:center;padding:12px 0;border-bottom:1px solid var(--line);cursor:pointer}
.trow:hover{background:color-mix(in srgb,var(--panel) 70%,transparent)}
.trow .name{font:600 13.5px var(--mono);word-break:break-all}
.trow .sc{font:600 18px var(--serif)} .trow .sc small{font:12px var(--sans);color:var(--muted);margin-left:4px}
.strip{display:flex;flex-wrap:wrap;gap:2px}
.cell{width:9px;height:14px;background:var(--pass);border:0;padding:0;border-radius:1px}
.cell.warn{background:var(--warn)} .cell.fail{background:var(--fail)} .cell.skip{background:var(--skip)}
.tmeta{grid-column:2/4;font-size:12px;color:var(--muted)}
.legend{display:flex;gap:16px;font-size:12px;color:var(--muted);margin:0 0 10px}
.legend i{display:inline-block;width:9px;height:12px;margin-right:5px;vertical-align:-2px}
.filters{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 12px}
select,input[type=search]{font:inherit;color:var(--ink);background:var(--panel);border:1px solid var(--line);padding:5px 8px;border-radius:4px}
table{width:100%;border-collapse:collapse;font-size:13.5px}
th{text-align:left;font-weight:600;color:var(--muted);padding:6px 8px;border-bottom:1px solid var(--line)}
td{padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top}
tr.row{cursor:pointer} tr.row:hover td{background:color-mix(in srgb,var(--panel) 70%,transparent)}
tr.detail td{background:var(--panel)}
td.mono{font-family:var(--mono);font-size:12.5px}
.empty{padding:28px;text-align:center;color:var(--muted)}
.skipped{font-size:13px;color:var(--muted);margin-top:14px}
footer{margin-top:60px;font-size:12px;color:var(--muted)}
@media (max-width:760px){.head{grid-template-columns:1fr}.grade{font-size:84px}.trow{grid-template-columns:1fr 60px}.trow .strip,.tmeta{grid-column:1/3}
  th:nth-child(n+5),td:nth-child(n+5){display:none}}
@media print{body{background:#fff}button,.filters{display:none}}
</style>
</head>
<body>
<main>
  <section class="head" aria-label="Summary">
    <div class="grade" id="grade"></div>
    <div>
      <h1>Tool reliability scorecard</h1>
      <div class="target" id="target"></div>
      <div class="tally" id="tally"></div>
    </div>
  </section>
  <div id="banners"></div>

  <h2>Findings with minimal repro</h2>
  <div id="findings"></div>

  <h2>Tools</h2>
  <div class="legend"><span><i style="background:var(--pass)"></i>passed</span><span><i style="background:var(--warn)"></i>warning</span><span><i style="background:var(--fail)"></i>failed</span>
  <span>One cell per test case. Click a cell to open it.</span></div>
  <div class="tools" id="tools"></div>
  <div class="skipped" id="skipped"></div>

  <h2>All cases</h2>
  <div class="filters">
    <select id="f-status" aria-label="Status"><option value="">All statuses</option><option value="fail">Failed</option><option value="warn">Warnings</option><option value="pass">Passed</option><option value="skip">Skipped</option></select>
    <select id="f-tool" aria-label="Tool"></select>
    <select id="f-cat" aria-label="Category"></select>
    <select id="f-strat" aria-label="Strategy"></select>
    <input id="f-q" type="search" placeholder="Search labels and responses" aria-label="Search">
    <span class="muted" id="count" style="align-self:center"></span>
  </div>
  <table><thead><tr><th>Status</th><th>Tool</th><th>Case</th><th>Result</th><th>Strategy</th><th>ms</th></tr></thead><tbody id="rows"></tbody></table>
  <div style="margin-top:12px"><button id="more" hidden>Show more</button></div>
  <footer id="foot"></footer>
</main>
<script id="data" type="application/json">__DATA__</script>
<script>
(function(){
const D = JSON.parse(document.getElementById('data').textContent);
const $ = id => document.getElementById(id);
const h = (tag, attrs, ...kids) => { const e = document.createElement(tag);
  for (const [k,v] of Object.entries(attrs||{})) { if (k==='class') e.className=v; else if (k.startsWith('on')) e.addEventListener(k.slice(2), v); else if (v!==false && v!=null) e.setAttribute(k,v); }
  for (const c of kids.flat()) if (c!=null) e.append(c.nodeType ? c : document.createTextNode(String(c))); return e; };
const S = D.summary, M = D.meta;
const TITLES = {crash:'Server crash',hang:'Hang / timeout',unhandled_exception:'Unhandled exception',silent_accept:'Silently accepted invalid input',command_injection:'Command injection',path_traversal:'Path traversal',ssrf:'SSRF',sql_error_leak:'SQL error leak',template_injection:'Template injection',injection_followed:'Injected instruction followed',reflected_injection:'Untrusted input echoed in output',leaky_error:'Internal details in errors',poor_error_message:'Unhelpful error message',soft_error:'Error returned as success',false_rejection:'Valid boundary value rejected',baseline_failed:'Baseline input rejected',nondeterministic:'Non-deterministic output',slow_response:'Slow response',good_rejection:'Clear rejection',accepted:'Handled',skipped:'Skipped'};
const gradeColor = g => ({A:'var(--pass)',B:'var(--pass)',C:'var(--warn)',D:'var(--fail)',F:'var(--fail)'})[g];

// header
const gEl = $('grade'); gEl.style.color = gradeColor(S.grade);
gEl.append(S.grade, h('small', null, Math.round(S.score) + ' / 100'));
$('target').textContent = M.target;
const tally = [['', S.total, 'cases'], ['f', S.fail, 'failed'], ['w', S.warn, 'warnings'], ['p', S.pass, 'passed']];
if (S.skip) tally.push(['', S.skip, 'skipped']);
tally.forEach(([c,n,l]) => $('tally').append(h('div', {class:c}, h('b', null, n.toLocaleString()), h('span', null, l))));
if (S.capped_by_critical) $('banners').append(h('div', {class:'banner'}, 'Grade capped at D: at least one critical finding (crash or code execution) was reproduced.'));
if (S.baseline && S.baseline.new_failures !== undefined) $('banners').append(h('div', {class:'banner'}, S.baseline.new_failures + ' new failure(s) and ' + S.baseline.fixed + ' fixed compared with the saved baseline' + (S.baseline.baseline_score!=null ? ' (baseline score ' + S.baseline.baseline_score + ').' : '.')));

// findings
const fWrap = $('findings');
const fs = D.repros.filter(r => r.status === 'fail');
const ws = D.repros.filter(r => r.status === 'warn');
function finding(g){
  const repro = JSON.stringify({tool:g.tool, arguments:g.args}, null, 2);
  const pre = h('pre', null, repro);
  const btn = h('button', {type:'button', onclick: () => { navigator.clipboard && navigator.clipboard.writeText(repro).then(() => { btn.textContent='Copied'; setTimeout(()=>btn.textContent='Copy',1200); }); }}, 'Copy');
  return h('div', {class:'finding ' + (g.status==='warn'?'warn':'')},
    h('h3', null, h('span', {class:'pill sev-'+g.severity}, g.severity), g.title, h('span', {class:'tool'}, g.tool), h('span', {class:'muted', style:'font-weight:400;font-size:13px'}, g.count + (g.count===1?' case':' cases'))),
    h('p', null, g.message),
    h('div', {class:'repro-head'}, h('span', null, 'Smallest reproducing input: ' + g.label), btn), pre,
    g.response ? h('details', null, h('summary', {class:'muted'}, 'Server response' + (g.http_status ? ' (HTTP ' + g.http_status + ')' : '')), h('pre', null, g.response)) : null);
}
if (!fs.length) fWrap.append(h('div', {class:'empty'}, 'No failing cases. Nice.'));
fs.slice(0, 25).forEach(g => fWrap.append(finding(g)));
if (fs.length > 25) fWrap.append(h('div', {class:'muted'}, (fs.length-25) + ' more failing groups are in the case table below.'));
if (ws.length) { const d = h('details', null, h('summary', {style:'cursor:pointer;margin:14px 0'}, ws.length + ' warning group(s)')); ws.forEach(g => d.append(finding(g))); fWrap.append(d); }

// tools
const byId = Object.fromEntries(D.results.map(r => [r.id + '|' + r.tool, r]));
const tools = $('tools');
D.tools.forEach(t => {
  const strip = h('div', {class:'strip'});
  D.results.filter(r => r.tool === t.name).forEach(r => strip.append(h('button', {class:'cell ' + r.status, type:'button', title: r.label + ' → ' + r.category, 'aria-label': r.status + ': ' + r.label,
    onclick: e => { e.stopPropagation(); openCase(r); }})));
  const cats = Object.entries(t.categories).map(([k,v]) => (TITLES[k]||k) + ' ×' + v).join(', ');
  tools.append(h('div', {class:'trow', onclick: () => { $('f-tool').value = t.name; render(true); $('rows').scrollIntoView({behavior:'smooth'}); }},
    h('div', {class:'name'}, t.name), h('div', {class:'sc', style:'color:'+gradeColor(t.grade)}, t.grade, h('small', null, Math.round(t.score))), strip,
    h('div', {class:'tmeta'}, t.total + ' cases · ' + t.fail + ' failed · ' + t.warn + ' warnings' + (cats ? ' · ' + cats : '') + (t.read_only_source === 'name' ? ' · read-only inferred from name' : ''))));
});
if (D.skipped_tools.length) $('skipped').textContent = 'Skipped in safe mode (' + D.skipped_tools.map(x => x.name + ' [' + x.reason + ']').join(', ') + '). Re-run with --allow-mutating to include them.';

// case explorer
const opt = (sel, label, vals) => { sel.append(h('option', {value:''}, label)); [...new Set(vals)].sort().forEach(v => sel.append(h('option', {value:v}, TITLES[v] || v))); };
opt($('f-tool'), 'All tools', D.results.map(r => r.tool));
opt($('f-cat'), 'All categories', D.results.map(r => r.category));
opt($('f-strat'), 'All strategies', D.results.map(r => r.strategy));
let limit = 150, open = null;
const order = {fail:0, warn:1, skip:2, pass:3}, sev = {critical:0, high:1, medium:2, low:3};
function filtered(){
  const st = $('f-status').value, tl = $('f-tool').value, ct = $('f-cat').value, sg = $('f-strat').value, q = $('f-q').value.toLowerCase();
  return D.results.filter(r => (!st || r.status===st) && (!tl || r.tool===tl) && (!ct || r.category===ct) && (!sg || r.strategy===sg) &&
    (!q || (r.label + ' ' + r.message + ' ' + r.response).toLowerCase().includes(q)))
    .sort((a,b) => order[a.status]-order[b.status] || sev[a.severity]-sev[b.severity] || a.tool.localeCompare(b.tool));
}
function detail(r){
  return h('tr', {class:'detail'}, h('td', {colspan:6},
    h('div', {class:'muted'}, 'Request' + (r.expect==='reject' ? ' (invalid input, should be rejected)' : r.expect==='accept' ? ' (valid input, should be accepted)' : '')),
    h('pre', null, JSON.stringify({tool:r.tool, arguments:r.args}, null, 2)),
    h('div', {class:'muted'}, 'Response' + (r.http_status ? ' (HTTP ' + r.http_status + ')' : r.is_error ? ' (isError)' : '')),
    h('pre', null, r.response || '(empty)')));
}
function render(reset){
  if (reset) limit = 150;
  const rows = filtered(), body = $('rows'); body.replaceChildren();
  $('count').textContent = rows.length.toLocaleString() + ' of ' + D.results.length.toLocaleString();
  if (!rows.length) body.append(h('tr', null, h('td', {colspan:6, class:'empty'}, 'No cases match these filters.')));
  rows.slice(0, limit).forEach(r => {
    const tr = h('tr', {class:'row', id:'case-'+r.id+'-'+r.tool.replace(/\W/g,'_'), tabindex:'0', onclick: () => toggle(tr, r), onkeydown: e => { if (e.key==='Enter') toggle(tr, r); }},
      h('td', null, h('span', {class:'pill ' + r.status}, r.status)), h('td', {class:'mono'}, r.tool), h('td', null, r.label),
      h('td', null, (TITLES[r.category]||r.category) + (r.is_new ? ' (new)' : '')), h('td', null, r.strategy), h('td', {class:'mono'}, Math.round(r.latency_ms)));
    body.append(tr);
  });
  $('more').hidden = rows.length <= limit;
}
function toggle(tr, r){ const nxt = tr.nextElementSibling; if (nxt && nxt.classList.contains('detail')) nxt.remove(); else tr.after(detail(r)); }
function openCase(r){ $('f-tool').value = r.tool; $('f-status').value = ''; $('f-cat').value=''; $('f-strat').value=''; $('f-q').value = r.label; render(true);
  const tr = $('rows').querySelector('tr.row'); if (tr) { toggle(tr, r); tr.scrollIntoView({behavior:'smooth', block:'center'}); } }
['f-status','f-tool','f-cat','f-strat'].forEach(i => $(i).addEventListener('change', () => render(true)));
$('f-q').addEventListener('input', () => render(true));
$('more').addEventListener('click', () => { limit += 200; render(false); });
render(true);
$('foot').textContent = 'mcpfuzz ' + M.version + ' · ' + M.started_at + ' · ' + M.duration_s + 's · seed ' + M.seed + ' · ' + (M.allow_mutating ? 'all tools fuzzed' : 'safe mode (read-only tools only)');
})();
</script>
</body>
</html>
"""


def render_html(data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=True, default=str).replace("</", "<\\/")
    return _TEMPLATE.replace("__DATA__", payload)
