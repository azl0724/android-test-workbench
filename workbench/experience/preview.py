"""Standalone, read-only Clone App evidence viewer."""

import json


def render(data: dict) -> str:
    """Embed a JSON data island without letting input close the script tag."""
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False)
    return _PAGE.replace("__DATA__", payload.replace("<", r"\u003c"))


_PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Clone App · Android Test Workbench</title>
<style>
* {box-sizing:border-box}
body {margin:0;background:#f4f6f9;color:#19293c;font:15px/1.6 system-ui,sans-serif;overflow-wrap:anywhere}
header {background:#12243a;color:white}
main,.bar {max-width:1140px;margin:auto;padding:0 24px}
.bar,.row,nav,.filters {display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.bar {padding-block:16px;font-weight:650}
.bar svg {color:#68e5c9}
nav {margin-left:auto;font-weight:500;font-size:14px;gap:22px}
nav a {color:#e0eaf2;text-decoration:none}
nav a:hover {color:#68e5c9}
section {margin:30px 0;scroll-margin:14px}
h1,h2,h3,p {margin:0}
h1 {font-size:32px;letter-spacing:-.8px}
h2 {font-size:21px}
h3 {font-size:17px}
small,.muted,footer {color:#546579;font-size:13px}
code {font:600 13px ui-monospace,monospace;color:#415771}
.push {margin-left:auto}
.grid {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;margin-top:12px}
.panel {background:white;border:1px solid #dae1e9;border-radius:14px;box-shadow:0 3px 7px #25375405}
.trial {padding:18px 20px;display:flex;flex-direction:column}
.trial h3 {flex:1}
.trial p {margin:8px 0}
ol {padding-left:22px;margin:6px 0}
ol.steps {padding:0;list-style:none;counter-reset:item;margin-bottom:14px}
.steps li {display:grid;grid-template-columns:27px 1fr auto;align-items:start;gap:8px;padding:10px 0;border-top:1px solid #eaf0f5;font-size:14px}
.steps li:before {counter-increment:item;content:counter(item,decimal-leading-zero);color:#546579;font:13px/23px monospace}
.steps li.alert {background:#fff7eb;margin:0 -10px;padding-inline:10px;border-radius:8px;border-color:transparent}
.cleanup {margin-top:auto;background:#eef4f8;padding:9px 12px;border-radius:8px;font-size:14px}
.badge {font-size:12px;font-weight:600;border-radius:6px;background:#eaf1fc;color:#26569a;padding:3px 8px}
.good {color:#006851;background:#dcf6ed}
.warn {color:#8f4600;background:#ffebc9}
.bad {color:#aa2a37;background:#ffe3e6}
.history {padding:18px 20px 0}
#retest,#review {padding:16px 18px}
#attempts {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(240px,100%),1fr));gap:10px;margin:14px 0}
#attempts article {border:1px solid #d8e4ed;padding:12px 14px;border-radius:9px}
#attempts article strong {font-variant-numeric:tabular-nums;font-size:18px}
#attempts article p {margin-top:5px}
#incident {border-left:4px solid #ae3040;border-radius:6px;background:#fff0f1;color:#842535;padding:10px 12px;margin:12px 0;font-size:14px}
#retestSteps {display:grid;grid-template-columns:repeat(11,minmax(0,1fr));gap:6px}
#retestSteps button {font:600 14px ui-monospace,monospace;padding:6px 0}
#retestSteps button[data-key] {border-bottom:3px solid #078775}
#retestDetail {margin:12px 0 0}
#retestDetail dl {display:grid;grid-template-columns:3em minmax(0,1fr);gap:8px;margin:10px 0 0}
#retestDetail dt {color:#546579}
#retestDetail dd {margin:0;white-space:pre-line}
#review .row {margin:10px 0}
#reviewList {max-height:350px;overflow:auto;scrollbar-gutter:stable}
#reviewList .line {display:grid;grid-template-columns:76px minmax(118px,1fr) auto 3fr;align-items:center;gap:12px;border-top:1px solid #e5ebf0;padding:10px 0;font-size:14px}
#reviewList button {min-height:32px;padding:5px 8px;font:13px monospace;color:#075c98}
#reviewList .place {display:block}
.track {display:flex;gap:3px;margin:14px 0 18px}
.track i {flex:1;height:7px;border-radius:2px;background:#d8e1eb}
.track i.pass {background:#06947c}
.filters {gap:8px;margin-bottom:16px}
button,select,input {font:inherit;font-size:14px;padding:8px 12px;border-radius:8px;background:white;border:1px solid #cdd7e2;color:#213550;min-height:40px;min-width:0}
input {flex:1;min-width:min(200px,100%)}
button,select,summary {cursor:pointer}
button[aria-pressed=true] {background:#173755;border-color:#173755;color:white}
button:hover,select:hover {border-color:#108473}
button:disabled {opacity:.55;cursor:default}
a {color:#055da0}
details {border-top:1px solid #dfe6ef}
summary {padding:13px 0;display:grid;grid-template-columns:8em 2fr 1fr auto 14px;align-items:center;gap:12px}
summary::-webkit-details-marker {display:none}
summary:after {content:'＋';color:#546579}
details[open]>summary:after {content:'−'}
summary:hover,details[open]>summary {color:#007464}
.detail {background:#f5f8fb;padding:16px;border-radius:10px;margin-bottom:14px;font-size:14px}
.detail p {margin-bottom:6px}
.detail .grid>div {padding:10px;background:white;border-radius:8px}
.frames {display:flex;flex-wrap:wrap;gap:12px}
.frames span {display:flex;gap:8px;align-items:center}
#current .panel {padding:14px 20px;margin-top:12px}
#current h3 {margin:12px 0}
#imports {margin:12px 0}
#imports input {max-width:100%;padding:6px;background:white}
#imports input::file-selector-button {background:#173755;color:white;border:none;border-radius:5px;padding:6px 10px;cursor:pointer}
#message {font-size:14px;color:#006851}
#message.error {color:#aa2a37}
.compare {margin:10px 0;padding:12px;background:#eef4f8;border-radius:8px;font-size:14px}
.compare button {margin:3px;padding:4px 8px;min-height:32px;font:13px monospace}
#results details {scroll-margin:12px}
#results details:focus {outline:2px solid #06947c}
footer {padding-bottom:32px}
#timeline {padding:20px}
#tiles {display:grid;grid-template-columns:repeat(auto-fit,minmax(42px,1fr));gap:5px;margin:12px 0}
#tiles button {padding:4px;font:600 13px ui-monospace,monospace}
#tiles button:nth-child(-n+17):not([aria-pressed=true]) {background:#edf7f6}
#frameInfo .row {margin-top:10px}
#frameInfo button {font-size:13px}
@media(max-width:730px) {
 #retest {padding:14px}
 #retestSteps {grid-template-columns:repeat(6,minmax(0,1fr))}
 #reviewList .line {grid-template-columns:62px 1fr auto;gap:8px}
 #reviewList .reason {grid-column:1/-1}
 main,.bar {padding-inline:14px}
 .grid {grid-template-columns:1fr}
 .bar nav {margin:0;width:100%;justify-content:space-between}
 section {margin:22px 0}
 .trial,.history,#current .panel {padding:14px}
 .push {margin-left:0}
 summary {grid-template-columns:1fr auto 14px;gap:5px}
 summary b {grid-column:1;grid-row:2}
 summary small {grid-column:1;grid-row:3}
 summary .badge,summary:after {grid-row:1/3}
 summary .badge {grid-column:2}
 summary:after {grid-column:3}
 input {flex-basis:100%}
 .filters {gap:6px}
 button,select {padding-inline:8px}
}
</style>
</head>
<body>
<header><div class="bar">
<svg width="28" height="28" viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
<rect x="2" y="6" width="18" height="20" rx="4"/><rect x="8" y="2" width="18" height="20" rx="4" fill="#12243a"/><path d="m12 12 3 3 7-7"/></svg>
Android Test Workbench
<nav><a href="#trials">真机记录</a><a href="#current">本轮全链路</a><a href="#history">历史入口</a></nav>
</div></header>
<main>
<section>
<div class="row"><h1>Clone App</h1><span class="badge" id="target"></span>
<small class="push">离线快照 · 仅供查阅</small></div>
<p id="note"></p>
</section>
<section id="retest" class="panel" hidden>
<div class="row"><h2>分身复测</h2><small id="retestTitle"></small></div>
<div id="attempts"></div>
<p class="muted" id="adapterNote"></p>
<div id="incident"><strong>独立失败记录 · 旧标记重现</strong><p></p><small></small></div>
<div class="row" style="margin-bottom:10px">
<small>选择步骤查看操作、预期与证据</small>
<button id="toggleRetest" class="push" aria-expanded="false" aria-controls="retestDetail">展开详情</button>
</div>
<div id="retestSteps" role="group" aria-label="分身复测步骤"></div>
<div id="retestDetail" class="detail" aria-live="polite" hidden></div>
</section>
<section id="review" class="panel" hidden>
<h2>原 26 个缺口的实测进展</h2>
<p class="muted">按原页面和控件核对。点击功能 ID 查看历史路径。分身业务步骤另计。</p>
<div class="row" id="reviewTabs"></div>
<div id="reviewList" aria-live="polite"></div>
</section>
<section id="trials">
<div class="row"><h2>真机记录</h2><small>历史核对与本轮试验分别记录</small></div>
<div class="grid" id="runs"></div>
</section>
<section id="current"><div class="row"><h2>本轮全链路</h2><code>clone-v1</code></div>
<div class="row" id="imports">
<label for="load">导入本轮用例</label>
<input type="file" id="load" accept=".json,application/json">
<button id="blocked">查看 18:16 受阻用例</button>
<button id="reset" disabled>恢复初始状态</button>
</div>
<p class="muted">选择本机 cases.json（最多 8 MB）。仅在本页比对 JSON，不上传文件，也不代表原始证据已通过验收。</p>
<p id="message" role="status"></p>
<div id="results"></div>
</section>
<section id="history" class="panel history">
<div class="row"><h2>历史入口</h2><span class="badge good" id="stats"></span><small id="baseline" class="push"></small></div>
<div class="track" aria-hidden="true"></div>
<div class="filters">
<button id="all" aria-pressed="true">全部</button><button id="gaps" aria-pressed="false">仅看缺口</button>
<select aria-label="历史分类"></select>
<input type="search" placeholder="搜索编号、入口、路径或原因" aria-label="搜索历史入口">
<button id="save">导出 JSON ↓</button>
</div>
<div class="row"><small id="count" aria-live="polite"></small><small class="push">展开查看操作路径和历史关联帧</small></div>
<div id="entries"></div>
</section>
<section class="panel" id="timeline">
<div class="row"><h2>历史帧索引</h2><small>01–17 探索 · 18–44 独立复测</small></div>
<p class="muted">选择帧号查看关联的入口。部分返回、启动或滚动帧只记录过程。</p>
<div id="tiles" aria-label="历史帧号"></div><div id="frameInfo" aria-live="polite"></div>
</section>
<footer>离线查阅不会操作设备。全链路验收以原始证据与独立核验结果为准。</footer>
</main>
<script type="application/json" id="data">__DATA__</script>
<script>
'use strict';
const data = JSON.parse(document.querySelector('#data').textContent);
const $ = selector => document.querySelector(selector);
const labels = new Map(Object.entries({
  verified:'已验证', blocked:'受阻', failed:'失败', observed:'已观察',
  unknown:'待确认', unsafe:'风险操作', inputs_or_mutations:'输入或修改',
  no_observable_change:'未见变化', depth_limit:'探索深度限制'
}));
function add(parent, tag, value = '', cls = '') {
  const node = document.createElement(tag);
  node.textContent = value;
  node.className = cls;
  parent.append(node);
  return node;
}
function badge(parent, status) {
  const tone = status === 'verified' ? 'good' : status === 'failed' ? 'bad'
    : status === 'observed' ? '' : 'warn';
  add(parent, 'span', labels.get(status) || status, 'badge ' + tone);
}

$('#target').textContent = data.target;
$('#note').textContent = data.note;
if (data.summary) {
  const {title, incident, cases} = data.summary;
  const chain = cases.filter(item => /^L(0[1-9]|1[01])$/.test(item.id))
    .sort((a,b) => a.id.localeCompare(b.id));
  $('#retest').hidden = false;
  $('#retestTitle').textContent = title;
  for (const attempt of data.summary.attempts || []) {
    const card = add($('#attempts'),'article');
    const top = add(card,'div','','row');
    add(top,'b',attempt.label);
    add(top,'strong',attempt.frames.length + ' / 11','push');
    add(card,'small',attempt.pairs + ' 对截图与 XML · 退出码 ' + attempt.exit);
    add(card,'p',attempt.note,'muted');
  }
  $('#adapterNote').textContent = data.summary.adapter_note || '';
  $('#incident p').textContent = incident;
  $('#incident small').textContent = data.summary.incident_evidence || '';
  const steps = $('#retestSteps'), detail = $('#retestDetail'), toggle = $('#toggleRetest');
  let selected = chain.find(item => item.id === 'L07') || chain[0];

  function showStep(item) {
    selected = item;
    detail.replaceChildren();
    const heading = add(detail, 'div', '', 'row');
    add(heading, 'code', item.id);
    add(heading, 'h3', item.label);
    badge(heading, item.status);
    add(heading, 'small', item.scope);
    add(detail, 'b', '复测步骤');
    const path = add(detail, 'ol');
    for (const step of item.steps) add(path, 'li', step);
    const facts = add(detail, 'dl');
    for (const [key, value] of [['预期',item.expected],['实际',item.actual],['证据',item.evidence]]) {
      add(facts, 'dt', key);
      add(facts, 'dd', value);
    }
    expand(true);
  }
  function expand(open) {
    detail.hidden = !open;
    toggle.setAttribute('aria-expanded', open);
    toggle.textContent = open ? '收起详情' : '展开详情';
    for (const button of steps.children)
      button.setAttribute('aria-pressed', open && button.textContent === selected.id);
  }
  for (const item of chain) {
    const button = add(steps, 'button', item.id);
    button.title = item.label;
    button.setAttribute('aria-label', item.id + ' ' + item.label);
    button.setAttribute('aria-controls', 'retestDetail');
    button.setAttribute('aria-pressed', 'false');
    if (['L07','L11'].includes(item.id)) button.dataset.key = item.id;
    button.onclick = () => showStep(item);
  }
  toggle.onclick = () => detail.hidden ? showStep(selected) : expand(false);
}
for (const trial of data.trials) {
  const card = add($('#runs'), 'article', '', 'trial panel');
  const heading = add(card, 'div', '', 'row');
  add(heading, 'h3', trial.title);
  add(heading, 'small', trial.pairs + ' 对 XML / PNG');
  add(card, 'p', trial.result);
  const list = add(card, 'ol', '', 'steps');
  for (const step of trial.steps) {
    const alert = ['blocked','failed'].includes(step.status);
    const li = add(list, 'li', '', alert ? 'alert' : '');
    const body = add(li, 'div');
    add(body, 'b', step.label);
    add(body, 'div', step.actual, 'muted');
    badge(li, step.status);
  }
  add(card, 'div', '清理 · ' + trial.cleanup, 'cleanup');
}
if (!data.trials.length) add($('#runs'), 'p', '暂无真机记录。');

function disclosure(parent, row, source, status) {
  const details = add(parent, 'details');
  const title = add(details, 'summary');
  add(title, 'code', row.id);
  add(title, 'b', row.label);
  add(title, 'small', source);
  badge(title, status);
  const detail = add(details, 'div', '', 'detail');
  if (row.reason) add(detail, 'p', row.reason);
  add(detail, 'b', '操作路径');
  const path = add(detail, 'ol');
  for (const step of row.steps) add(path, 'li', step);
  return detail;
}
function currentCase(parent, row) {
  const body = disclosure(parent, row, row.module, row.status);
  body.parentElement.id = 'case-' + row.id;
  body.parentElement.tabIndex = -1;
  add(body, 'p', '前置条件 · ' + row.precondition);
  add(body, 'p', '预期 · ' + row.expected);
  const grid = add(body, 'div', '', 'grid');
  for (const [label, run] of [['首轮',row.first], ['复测',row.replay]]) {
    const col = add(grid, 'div');
    add(col, 'b', label + ' · ' + (!run ? '暂无记录' : run.passed ? '通过' : '未通过'));
    if (run) {
      add(col, 'p', run.actual);
      add(col, 'code', run.before.name + ' → ' + run.after.name);
    }
  }
}
function check(ok, message) {
  if (!ok) throw new Error(message);
}
function fields(obj, keys, where) {
  check(obj && typeof obj === 'object' && !Array.isArray(obj) &&
    Object.keys(obj).length === keys.length && keys.every(k => Object.hasOwn(obj,k)),
    where + ' 字段缺失或含额外字段');
}
const nonempty = s => typeof s === 'string' && s.trim().length > 0;

function validateRun(run, id, sessions, frames) {
  if (run === null) return;
  fields(run, ['session','before','after','actual','passed'], id);
  check(nonempty(run.session) && nonempty(run.actual) && typeof run.passed === 'boolean',
    id + ' 会话或断言无效');
  check(!/[\s\u0085\u001c-\u001f]/.test(run.session), id + ' 会话别名含空白符');
  sessions.add(run.session);
  for (const proof of [run.before, run.after]) {
    fields(proof, ['name','xml','png'], id);
    check(nonempty(proof.name) && /^[A-Za-z0-9_-]+$/.test(proof.name) && [proof.xml,proof.png].every(s =>
      typeof s === 'string' && /^[a-f0-9]{64}$/.test(s)), id + ' 证据帧或摘要无效');
    const seen = frames.get(proof.name);
    check(!seen || (seen.session === run.session && seen.xml === proof.xml && seen.png === proof.png),
      id + ' 证据帧跨会话复用或摘要冲突');
    frames.set(proof.name, {session:run.session, xml:proof.xml, png:proof.png});
  }
  check(run.before.name !== run.after.name, id + ' 前后证据帧重复');
}

function validateImport(doc, history) {
  fields(doc, ['version','target','cases','coverage'], '用例文件');
  check(doc.version === 'clone-v1' && doc.target === 'com.pengyou.cloneapp',
    '版本或目标包不匹配');
  check(Array.isArray(doc.cases), 'cases 应为列表');
  const missing = new Set(history.map(r => r.id));
  check(missing.size === 32 && history.length === 32, '历史入口集不完整');
  const ids = new Set(), first = new Set(), replay = new Set(), frames = new Map();
  const counts = {known:0,executed:0,verified:0,failed:0,blocked:0,
    baseline_known:0,baseline_executed:0,baseline_verified:0};
  for (const row of doc.cases) {
    fields(row, ['id','module','label','precondition','steps','expected','runnable',
      'status','reason','first','replay'], '用例');
    const id = row.id;
    check(nonempty(id) && /^(F[0-9]{4}|N[a-f0-9]{16}|L0[1-9]|L1[01])$/.test(id),
      '用例编号格式错误');
    check(!ids.has(id), id + ' 重复');
    ids.add(id);
    check([row.module,row.label,row.precondition,row.expected].every(nonempty) &&
      typeof row.runnable === 'boolean' && typeof row.reason === 'string' &&
      Array.isArray(row.steps) && row.steps.length && row.steps.every(nonempty),
      id + ' 描述、可执行标记或步骤无效');
    validateRun(row.first,id,first,frames);
    validateRun(row.replay,id,replay,frames);
    check(!row.replay || row.first, id + ' 缺少首轮记录');
    check(['verified','failed','blocked'].includes(row.status), id + ' 状态无效');
    const passed = row.first?.passed === true && row.replay?.passed === true;
    if (row.status === 'verified') {
      check(row.runnable && passed, id + ' 缺少两轮通过断言');
    } else {
      check(nonempty(row.reason) && !passed, id + ' 原因缺失或断言矛盾');
      if (row.status === 'failed') {
        check(row.first?.passed === false || row.replay?.passed === false,
          id + ' 缺少失败断言');
      }
    }
    if (id.startsWith('L')) continue;
    counts.known++;
    counts[row.status]++;
    if (row.first) counts.executed++;
    if (id.startsWith('F')) {
      check(missing.delete(id), id + ' 不在历史入口中');
      counts.baseline_known++;
      if (row.first) counts.baseline_executed++;
      if (passed) counts.baseline_verified++;
    }
  }
  check(!missing.size, '缺少历史入口');
  check([...ids].filter(id => id.startsWith('L')).length === 11, '必须包含 L01 至 L11');
  check(first.size <= 1 && replay.size <= 1 && ![...first].some(s => replay.has(s)),
    '首轮和复测应各使用一个独立会话');
  fields(doc.coverage, Object.keys(counts), 'coverage');
  for (const key of Object.keys(counts)) {
    check(doc.coverage[key] === counts[key], '统计不符 · ' + key);
  }
}

function compareHistory(panel, cases, history) {
  const byId = new Map(cases.map(r => [r.id,r]));
  const gaps = history.filter(r => !r.verified);
  const box = add(panel, 'div', '', 'compare');
  add(box,'b','与历史入口对照 · 点击编号查看本轮记录');
  function group(label, rows) {
    const line = add(box,'div');
    add(line,'span',label + ' ' + rows.length + ' 项　');
    for (const row of rows) {
      const button = add(line,'button',row.id);
      button.onclick = () => {
        const item = document.getElementById('case-' + row.id);
        item.open = true;
        item.focus();
        item.scrollIntoView({block:'start'});
      };
    }
  }
  group('历史缺口 ' + gaps.length + ' 项中，本轮新增通过',
    gaps.filter(r => byId.get(r.id)?.status === 'verified'));
  const previous = history.filter(r => r.verified && byId.has(r.id));
  group('历史已通过，本轮未执行', previous.filter(r => !byId.get(r.id).first));
  group('历史已通过，本轮执行后受阻', previous.filter(r => {
    const item = byId.get(r.id);
    return item.first && item.status === 'blocked';
  }));
  group('历史已通过，本轮失败', previous.filter(r => byId.get(r.id).status === 'failed'));
}

function showCurrent(doc) {
  const panel = document.createElement('div');
  if (doc) {
    panel.className = 'panel';
    const {cases, coverage:c, target} = doc;
    add(panel, 'small', target + ' · 仅展示已收录记录');
    const chain = cases.filter(r => r.id.startsWith('L')).sort((a,b) => a.id.localeCompare(b.id));
    const verified = chain.filter(r => r.status === 'verified').length;
    const attempted = chain.filter(r => r.first).length;
    const summary = add(panel, 'div', '', 'row');
    add(summary, 'h3', '链路已验证 ' + verified + ' / 11');
    add(summary, 'small', '有首轮证据 ' + attempted + ' 步');
    const next = chain.find(r => r.status !== 'verified');
    if (next) {
      const jump = add(summary, 'button', '首个未通过步骤 · ' + next.id, 'push');
      jump.id = 'show-gap';
      jump.onclick = () => {
        const item = document.getElementById('case-' + next.id);
        item.open = true;
        item.focus();
        item.scrollIntoView({block:'start'});
      };
    }
    add(panel, 'p', '原 32 个入口本轮执行 ' + c.baseline_executed + ' 个，验证 ' +
      c.baseline_verified + ' 个。另发现 ' + (c.known - c.baseline_known) + ' 个新入口。');
    compareHistory(panel, cases, data.entries);
    for (const item of chain) currentCase(panel,item);
    add(panel, 'h3', '本轮入口 ' + c.known + ' · 已执行 ' + c.executed + ' · 已验证 ' +
      c.verified + ' · 失败 ' + c.failed + ' · 受阻 ' + c.blocked);
    for (const item of cases) if (!item.id.startsWith('L')) currentCase(panel,item);
  } else {
    add(panel, 'span', '尚未导入单次任务的 cases.json', 'badge warn');
    add(panel, 'span', ' 尚未收录 11 步链路与本轮入口结果，无法判断是否通过。', 'muted');
  }
  $('#results').replaceChildren(panel);
}
showCurrent(data.current);
const picker = $('#load'), reset = $('#reset'), message = $('#message');
$('#blocked').onclick = () => {
  validateImport(data.preflight, data.entries);
  showCurrent(data.preflight);
  message.className = '';
  message.textContent = '18:16 预检快照 · 11 个步骤和 32 个入口均未执行，未计入历史结果。';
  reset.disabled = false;
};
picker.onchange = async () => {
  const file = picker.files[0];
  if (!file) return;
  picker.disabled = true;
  $('#blocked').disabled = true;
  const previous = reset.disabled;
  reset.disabled = true;
  try {
    check(file.size <= 8 * 1024 * 1024, '文件超过 8 MB');
    const doc = JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer()));
    validateImport(doc,data.entries);
    showCurrent(doc);
    message.className = '';
    message.textContent = '正在查看本地导入结果 · ' + file.name;
    reset.disabled = false;
  } catch (error) {
    reset.disabled = previous;
    message.className = 'error';
    message.textContent = '导入失败，保留原结果 · ' +
      (error instanceof SyntaxError ? 'JSON 格式错误' : error.message);
  } finally {
    picker.disabled = false;
    $('#blocked').disabled = false;
    picker.value = '';
  }
};
reset.onclick = () => {
  showCurrent(data.current);
  message.textContent = '';
  reset.disabled = true;
};

function historicalCase(parent, row) {
  const body = disclosure(parent, row, row.source, row.category);
  add(body, 'p', '来源 · ' + row.source + '　深度 ' + row.depth +
    (row.executed ? '　历史已执行' : '　历史未执行'));
  add(body, 'b', '历史关联帧');
  if (row.replay?.length) add(body, 'p', '前两帧来自探索，其余为独立复测。', 'muted');
  const frames = add(body, 'div', '', 'frames');
  if (!row.frames.length) add(frames, 'small', '无关联帧');
  for (const name of row.frames) {
    const group = add(frames, 'span');
    add(group, 'code', name);
    if (data.local_only === true && /^frame-[0-9]{4}$/.test(name)) {
      for (const ext of ['png','xml']) {
        const link = add(group, 'a', ext.toUpperCase());
        link.href = 'frames/' + name + '.' + ext;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
      }
    }
  }
}
const entries = data.entries;
const gaps = entries.filter(r => !r.verified);
const size = entries.length;
$('#stats').textContent = '已验证 ' + (size-gaps.length) + ' / ' + size +
  '　已执行 ' + entries.filter(r => r.executed).length;
$('#baseline').textContent = '基线 ' + data.baseline.commit.slice(0,8) + ' · ' + data.baseline.pairs + ' 对 XML / PNG';
for (const entry of entries) add($('.track'), 'i', '', entry.verified ? 'pass' : '');
const all = $('#all'), gap = $('#gaps'), select = $('select'), search = $('input[type="search"]');
all.textContent += ' ' + size;
gap.textContent += ' ' + gaps.length;
let subset = entries;
let visible;
function filterRows() {
  const term = search.value.trim().toLowerCase();
  visible = subset.filter(r => (!select.value || r.category === select.value) &&
    [r.id,r.label,r.source,r.reason,...r.steps,...r.frames].join(' ').toLowerCase().includes(term));
  $('#count').textContent = visible.length ? '显示 ' + visible.length + ' 项' : '无匹配项，请调整筛选或搜索内容。';
  $('#save').disabled = !visible.length;
  $('#entries').replaceChildren();
  for (const row of visible) historicalCase($('#entries'), row);
}
function scope(rows) {
  subset = rows;
  all.setAttribute('aria-pressed', rows === entries);
  gap.setAttribute('aria-pressed', rows === gaps);
  select.replaceChildren(new Option('全部分类',''));
  for (const category of new Set(rows.map(r => r.category))) {
    const count = rows.filter(r => r.category === category).length;
    select.add(new Option((labels.get(category) || category) + ' ' + count, category));
  }
  filterRows();
}
all.onclick = () => scope(entries);
gap.onclick = () => scope(gaps);
select.onchange = search.oninput = filterRows;
$('#save').onclick = () => {
  const blob = new Blob([JSON.stringify(visible,null,2)], {type:'application/json'});
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = 'clone-history.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
};
scope(entries);
if (data.review) {
  $('#review').hidden = false;
  function showReview(key) {
    for (const b of $('#reviewTabs').children)
      b.setAttribute('aria-pressed', String(b.dataset.filter === key));
    const list = $('#reviewList');
    list.replaceChildren();
    for (const item of gaps) {
      const [status, reason] = data.review[item.id];
      if (key && key !== status) continue;
      const line = add(list, 'div', '', 'line');
      const jump = add(line, 'button', item.id);
      jump.onclick = () => {
        search.value = item.id;
        scope(entries);
        const match = document.querySelector('#entries details');
        match.open = true;
        match.querySelector('summary').focus();
        match.scrollIntoView({block:'center'});
      };
      const name = add(line, 'div', item.label);
      add(name, 'small', item.source, 'place');
      badge(line, status);
      add(line, 'div', reason, 'reason');
    }
    list.scrollTop = 0;
  }
  for (const [key, label] of [['','全部'],['verified','新增通过'],['failed','明确失败'],['blocked','仍受阻']]) {
    const count = gaps.filter(item => !key || data.review[item.id][0] === key).length;
    const choice = add($('#reviewTabs'), 'button', label + ' ' + count);
    choice.dataset.filter = key;
    choice.disabled = count === 0;
    choice.onclick = () => showReview(key);
  }
  showReview('verified');
}
const frameTiles = $('#tiles'), selectedFrame = $('#frameInfo');
const frameButtons = [];
function showFrame(n) {
  const name = 'frame-' + String(n).padStart(4, '0');
  const matches = entries.filter(r => r.frames.includes(name));
  for (const [i, button] of frameButtons.entries()) {
    button.setAttribute('aria-pressed', n === i + 1);
  }
  selectedFrame.replaceChildren();
  const title = add(selectedFrame,'div','','row');
  add(title,'code',name);
  add(title,'b', n <= 17 ? '首次探索' : '独立复测');
  if (data.local_only === true) {
    for (const ext of ['png','xml']) {
      const a = add(title, 'a', '打开 ' + ext.toUpperCase());
      a.href = 'frames/' + name + '.' + ext;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
    }
  }
  const links = add(selectedFrame,'div','','row');
  if (!matches.length) {
    const actions = {1:'启动前',7:'返回后、滚动前',12:'返回后、滚动前',
      13:'滚动后、返回前',14:'返回后',15:'启动前'};
    add(links,'span','过程帧 · ' + (actions[n] || '未直接关联点击入口'),'muted');
  }
  for (const row of matches) {
    const jump = add(links,'button',row.id + ' · ' + row.label);
    jump.onclick = () => {
      search.value = row.id;
      scope(entries);
      const item = document.querySelector('#entries details');
      item.open = true;
      item.scrollIntoView({block:'center'});
    };
  }
}
for (let n=1; n<=data.baseline.pairs; n++) {
  const tile = add(frameTiles,'button',String(n).padStart(2,'0'));
  frameButtons.push(tile);
  tile.onclick = () => showFrame(n);
}
if (frameButtons.length) showFrame(2);
</script>
</body>
</html>
"""
