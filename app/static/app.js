/* ICU 中俄文案校稿台 — vanilla JS, no build step / no CDN. */
"use strict";

/* ------------------------------------------------------------- tiny helpers */
const $ = (id) => document.getElementById(id);

const TAB_ID =
  sessionStorage.getItem("icu_tab_id") ||
  "tab-" + Math.random().toString(16).slice(2, 8) + Math.random().toString(16).slice(2, 6);
sessionStorage.setItem("icu_tab_id", TAB_ID);

const KIND_LABEL = { missing: "缺参", extra: "多参", mixed: "缺参+多参" };
const STATUS_LABEL = { pending: "待入账", accepted: "已入账", rejected: "已退回" };
const LEDGER_LABEL = {
  seed: "载入演示数据",
  current_saved: "保存现用稿",
  revision_submitted: "提交俄文修订",
  revision_accepted: "修订入账",
  accepted_into_current: "俄文稿写入现用稿",
  revision_rejected: "修订退回",
  revision_accepted_dupe: "修订入账",
};

let currentReport = null;
let reportSourceLabel = "";
let trialState = "live";
let groupFilter = "all";
let lastCurrentUpdatedAt = null;
let revSignature = "";
let pollInFlight = false;

function esc(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function trimDisplay(s) {
  return String(s == null ? "" : s).replace(/^\s+|\s+$/g, "");
}

function fmtTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso;
  return d.toLocaleString("zh-CN", { hour12: false });
}

let toastTimer = null;
function toast(message, type) {
  const el = $("toast");
  el.textContent = message;
  el.className = "toast" + (type ? " " + type : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 4200);
}

async function api(path, options = {}) {
  const opts = { headers: {}, ...options };
  if (opts.body && typeof opts.body !== "string") {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.body);
  }
  const resp = await fetch(path, opts);
  let data = null;
  try { data = await resp.json(); } catch (_) { data = null; }
  if (!resp.ok) {
    const err = new Error((data && (data.message || data.error)) || `HTTP ${resp.status}`);
    err.status = resp.status;
    err.data = data;
    throw err;
  }
  return data;
}

/* ------------------------------------------------------------- mapping cfg */
function mappingFromInputs() {
  const get = (id) => $(id).value.trim();
  const zh = { var: get("map-zh-var"), live: get("map-zh-live"), replay: get("map-zh-replay"),
    locale: $("map-zh-locale").value };
  const ru = { var: get("map-ru-var"), live: get("map-ru-live"), replay: get("map-ru-replay"),
    locale: $("map-ru-locale").value };
  if (zh.var && zh.live && zh.replay && ru.var && ru.live && ru.replay) {
    return { zh, ru };
  }
  return null; // server auto-detects
}

function fillMapping(cfg) {
  if (!cfg) return;
  for (const col of ["zh", "ru"]) {
    const m = cfg[col];
    if (!m) continue;
    $(`map-${col}-var`).value = m.var || "";
    $(`map-${col}-live`).value = m.live || "";
    $(`map-${col}-replay`).value = m.replay || "";
    const localeSel = $(`map-${col}-locale`);
    if (localeSel && m.locale) {
      localeSel.value = ["zh", "ru", "en"].includes(m.locale) ? m.locale : "en";
    }
  }
}

function maxCountValue() {
  const v = parseInt($("max-count").value, 10);
  if (!Number.isInteger(v) || v < 0 || v > 100000000) {
    throw new Error("人数上限需为 0–100000000 之间的整数");
  }
  return v;
}

/* ------------------------------------------------------------- report view */
function renderParseStatus(report) {
  const p = report && report.parse;
  if (!p) return;
  for (const col of ["zh", "ru"]) {
    const el = $(`${col}-parse`);
    if (p[col].ok) {
      el.textContent = "✓ ICU 语法正常";
      el.className = "parse-status ok";
    } else {
      const msg = (p[col].errors[0] && p[col].errors[0].message) || "解析失败";
      el.textContent = "✗ " + msg;
      el.className = "parse-status err";
      el.title = JSON.stringify(p[col].errors, null, 2);
    }
  }
}

function renderSummary(report) {
  const s = report.summary || {};
  const cards = [
    { num: s.scenarios ?? 0, lbl: "同状态×人数覆盖场景", cls: "" },
    { num: s.ok ?? 0, lbl: "参数一致（合格）", cls: "ok" },
    { num: s.failing ?? 0, lbl: "存在差异的场景", cls: "bad" },
    { num: s.groups ?? 0, lbl: "差异分支组", cls: "missing" },
    { num: (s.missing_groups ?? 0) + (s.extra_groups ?? 0) + (s.mixed_groups ?? 0),
      lbl: `缺参组 ${s.missing_groups ?? 0} / 多参组 ${s.extra_groups ?? 0}`, cls: "extra" },
  ];
  $("summary").innerHTML = cards
    .map((c) => `<div class="stat ${c.cls}"><div class="num">${c.num}</div><div class="lbl">${esc(c.lbl)}</div></div>`)
    .join("");

  const notes = [];
  notes.push(`覆盖人数代表点 ${report.witnesses ? report.witnesses.length : 0} 个（含全部 =n、各 plural 类别见证、0 / 上限及大数量锚点）；上限 ${report.max_count.toLocaleString("zh-CN")}。`);
  if (report.coverage_warnings && report.coverage_warnings.length) {
    notes.push(...report.coverage_warnings);
  }
  const noteEl = $("coverage-note");
  noteEl.className = "coverage-note" + (report.coverage_warnings && report.coverage_warnings.length ? " warning" : "");
  noteEl.innerHTML = notes.map((n) => `<div>${esc(n)}</div>`).join("");

  $("report-source").innerHTML = reportSourceLabel
    ? `<span class="tag">${esc(reportSourceLabel)}</span>`
    : "";
}

function paramChips(params, kind) {
  if (!params || !params.length) return `<span class="chip param ok">（无变量）</span>`;
  return params.map((p) => {
    const cls = kind === "missing" ? "missing" : kind === "extra" ? "extra" : "ok";
    return `<span class="chip param ${cls}">{${esc(p)}}</span>`;
  }).join("");
}

function renderGroups() {
  if (!currentReport) return;
  const all = currentReport.groups || [];
  const groups = groupFilter === "all"
    ? all
    : all.filter((g) => (groupFilter === "missing" ? g.missing.length > 0 : g.extra.length > 0));
  const root = $("groups");
  if (!all.length) {
    root.innerHTML = `
      <div class="no-groups">✓ 所有覆盖分支的变量名完全一致
        <p>在直播 / 回放两种状态、0–${currentReport.max_count.toLocaleString("zh-CN")} 人数的分支覆盖下，中文与俄文填入正文的变量名（# 计为人数变量）均匹配。</p>
      </div>`;
    return;
  }
  if (!groups.length) {
    root.innerHTML = `<div class="empty-hint">当前筛选下没有差异组。</div>`;
    return;
  }
  root.innerHTML = groups.map(groupCardHtml).join("");
}

function groupCardHtml(g) {
  const hint = g.count_hint
    ? `<div class="count-hint">📊 ${esc(g.count_hint.text)}</div>` : "";
  const missingChips = g.missing.length
    ? g.missing.map((p) => `<span class="chip param missing">{${esc(p)}}</span>`).join("")
    : `<span class="hint">无</span>`;
  const extraChips = g.extra.length
    ? g.extra.map((p) => `<span class="chip param extra">{${esc(p)}}</span>`).join("")
    : `<span class="hint">无</span>`;
  return `
  <article class="group-card kind-${g.kind}" data-group-id="${esc(g.id)}" data-state="${esc(g.state)}">
    <div class="group-head">
      <span class="badge state">${esc(g.state_label)} · ${esc(g.state)}</span>
      <span class="badge kind-${g.kind}">${esc(KIND_LABEL[g.kind] || g.kind)}</span>
      <span class="badge id">${esc(g.id)}</span>
      <span class="group-title">同一状态与人数命中的分支对</span>
      <span class="group-meta">示例人数 n=${g.example_n} · 聚合代表点 ${g.counts_total} 个</span>
    </div>
    <div class="branch-pair">
      <div class="branch-box zh">
        <div class="branch-path">中文命中路径：${esc(g.zh.label)}</div>
        <pre>${esc(trimDisplay(g.zh.template))}</pre>
        <div class="param-line">${paramChips(g.zh.params, "ok")}</div>
      </div>
      <div class="arrow" aria-hidden="true">⇄</div>
      <div class="branch-box ru">
        <div class="branch-path">俄文命中路径：${esc(g.ru.label)}</div>
        <pre>${esc(trimDisplay(g.ru.template))}</pre>
        <div class="param-line">${paramChips(g.ru.params, "ok")}</div>
      </div>
    </div>
    <div class="diff-summary">
      <span>中文有、俄文缺：</span>${missingChips}
      <span style="margin-left:10px">俄文多出：</span>${extraChips}
    </div>
    ${hint}
    <div class="group-trial-row">
      <label>试显输入（人数）
        <input class="group-n" type="number" min="0" max="${currentReport.max_count}" step="1" value="${g.example_n}" inputmode="numeric">
      </label>
      <button type="button" class="btn primary small" data-action="group-trial">🔍 点开试显</button>
      <span class="hint">用该组的状态与所填人数，分别渲染中 / 俄现用稿</span>
      <div class="group-render" hidden></div>
    </div>
  </article>`;
}

function renderReport(report, sourceLabel) {
  currentReport = report;
  reportSourceLabel = sourceLabel || "";
  renderParseStatus(report);
  renderSummary(report);
  renderGroups();
  if (report.resolved_state) fillMapping(report.resolved_state);
}

/* ------------------------------------------------------------- trial render */
function renderColumnsHtml(render) {
  const cols = [
    { key: "zh", name: "中文渲染", cls: "zh" },
    { key: "ru", name: "Русский 渲染", cls: "ru" },
  ];
  return `<div class="render-grid">` + cols.map((c) => {
    const col = render.columns[c.key];
    if (!col) return "";
    return `
      <div class="render-col ${c.cls}">
        <div class="render-head">
          <span class="lang">${c.name}（${esc(render.state_label)} · n=${render.n}）</span>
          <span class="path">${esc(col.label)}</span>
        </div>
        <div class="render-text">${esc(trimDisplay(col.text))}</div>
        <div class="render-params">${paramChips(col.params, "ok")}</div>
      </div>`;
  }).join("") + `</div>`;
}

async function runTrial(state, n, targetEl) {
  const body = { state, n: Number(n) };
  const cfg = mappingFromInputs();
  if (cfg) body.state_cfg = cfg;
  try {
    const data = await api("/api/render", { method: "POST", body });
    targetEl.innerHTML = renderColumnsHtml(data.render);
    targetEl.classList.remove("trial-error");
  } catch (err) {
    targetEl.innerHTML = `<div class="trial-error">试显失败：${esc(err.message)}</div>`;
  }
}

async function runGlobalTrial() {
  const nRaw = $("trial-n").value;
  const n = parseInt(nRaw, 10);
  if (!Number.isInteger(n) || n < 0 || n > 100000000) {
    toast("人数需为 0–100000000 的整数", "err");
    return;
  }
  const btn = $("btn-trial");
  btn.disabled = true;
  try {
    await runTrial(trialState, n, $("trial-result"));
  } finally {
    btn.disabled = false;
  }
}

/* ------------------------------------------------------------- revisions */
function gateBoxHtml(rev) {
  const g = rev.gate;
  if (!g) return "";
  const cov = g.coverage || {};
  const covNote = cov.representative_counts
    ? `<div class="hint" style="margin-top:6px">全区间符号覆盖：${cov.representative_counts} 个人数代表点 / ${cov.scenarios} 个（状态×人数）场景，覆盖 0–${Number(cov.max_count).toLocaleString("zh-CN")} 的每类 plural 分支（含全部 =n 特例），无需逐个试跑。</div>`
    : "";
  if (g.accepted) {
    const fixed = (g.fixed_groups || []).map((x) =>
      `<li>${esc(x.state_label)} · 代表 n=${x.example_n}：修复 ${esc(x.kind)} 组差异（${(x.missing || []).concat(x.extra || []).map((p) => "{" + p + "}").join("、") || "参数对齐"}），组内 ${x.counts_total} 个代表场景全部合格</li>`).join("");
    const remaining = (g.remaining_groups || []).map((x) =>
      `<li>${esc(x.state_label)} · 代表 n=${x.n}：仍有 ${esc(x.kind)} 差异（缺 ${(x.missing || []).map((p) => "{" + esc(p) + "}").join("、") || "无"} / 多 ${(x.extra || []).map((p) => "{" + esc(p) + "}").join("、") || "无"}），可在后续修订一并处理</li>`).join("");
    return `<div class="gate-box ok"><b>提交时预检通过</b>：可完整修复 ${g.fixed_groups.length} 组原错误分支，且未改动任何合格分支。<ul>${fixed}</ul>${
      remaining ? `<div class="hint" style="margin-top:6px">尚有未处理的原错误组（不影响本次入账）：<ul>${remaining}</ul></div>` : ""
    }${covNote}</div>`;
  }
  const reasons = (g.reasons || []).map((r) => `<li>${esc(r)}</li>`).join("");
  return `<div class="gate-box bad"><b>提交时预检不通过</b>（入账时会再次按最新现用稿校验）：<ul>${reasons}</ul>${covNote}</div>`;
}

const EXAMPLE_TYPE_LABEL = {
  preservation_violation: "合格分支被改动",
  unfixed_group: "原错误组未修复",
  partially_fixed_group: "仅修组内部分人数（=n 特例）",
  parse_error: "ICU 语法错误",
  render_error: "取文案失败",
};

function tplBlock(title, text, cls) {
  return `<div class="ex-tpl ${cls || ""}"><span class="ex-tpl-title">${esc(title)}</span>${esc(trimDisplay(text || ""))}</div>`;
}

function examplesHtml(revId, examples) {
  if (!examples || !examples.length) return "";
  const items = examples.slice(0, 8).map((e) => {
    const head = [
      e.state_label || (e.state ? (e.state === "replay" ? "回放" : "直播") : ""),
      e.n != null ? `n=${e.n}` : "",
      EXAMPLE_TYPE_LABEL[e.type] || e.type,
      e.kind ? KIND_LABEL[e.kind] || e.kind : "",
    ].filter(Boolean).join(" · ");
    let body = "";
    if (e.base_template || e.ru_template || e.zh_template || e.candidate_template) {
      body = tplBlock("中文源稿（命中：" + (e.zh_branch || "") + "）", e.zh_template, "zh");
      body += tplBlock("现用俄文 · 入账当时（命中：" + (e.ru_branch || e.branch || "") + "）",
        e.base_template || e.ru_template, "ru-base");
      if (e.candidate_template) {
        body += tplBlock("修订俄文 · 入账当时", e.candidate_template, "ru-cand");
      }
      if (e.missing || e.extra) {
        body += `<div class="ex-tpl">缺参：${esc((e.missing || []).map((p) => "{" + p + "}").join(", ") || "无")}；多参：${esc((e.extra || []).map((p) => "{" + p + "}").join(", ") || "无")}</div>`;
      }
      if (e.counts_total != null) {
        const shown = (e.counts || []).slice(0, 12).join(", ");
        body += `<div class="ex-tpl counts-line">该组在 0–上限 内受影响人数共 ${e.counts_total} 个${
          e.counts_truncated ? "（下列仅展示前 " + (e.counts || []).length + " 个）" : ""
        }：${esc(shown)}${e.counts_truncated ? " …" : ""}</div>`;
      }
      if (e.fixed_counts && e.fixed_counts.length) {
        body += `<div class="ex-tpl counts-line ok-counts">已修好的人数（示例）：${esc(e.fixed_counts.join(", "))}</div>`;
        body += `<div class="ex-tpl counts-line bad-counts">仍有问题的人数（示例）：${esc(e.broken_counts.join(", "))}</div>`;
      }
    } else if (e.message) {
      body = tplBlock("", e.message, "");
    }
    const canCompare = e.state && e.n != null;
    const compare = canCompare ? `
      <div class="ex-compare-row">
        <label class="ex-compare-n">对照人数
          <input type="number" min="0" max="100000000" step="1" value="${e.n}" inputmode="numeric" data-ex-n>
        </label>
        <button type="button" class="btn small primary" data-action="example-render"
          data-rev-id="${esc(revId)}" data-state="${esc(e.state)}" data-n="${e.n}">
          🔍 点开对照（入账当时两份俄文 + 中文）
        </button>
        <span class="hint">按修订卡上冻结的现用稿快照渲染，日后换稿也能复看</span>
      </div>
      <div class="ex-render" hidden></div>` : "";
    return `<details class="example-item" ${e.type === "partially_fixed_group" ? "open" : ""}>
      <summary class="ex-head">${esc(head)}</summary>
      ${body}
      ${compare}
    </details>`;
  }).join("");
  return `<div class="gate-examples">${items}</div>`;
}

function snapshotColumnsHtml(payload) {
  const cols = [
    { key: "zh", name: "中文源稿", cls: "zh" },
    { key: "base_ru", name: "现用俄文（入账当时）", cls: "ru" },
    { key: "candidate_ru", name: "修订俄文（入账当时）", cls: "ru-cand" },
  ];
  return `<div class="render-grid three-cols">` + cols.map((c) => {
    const col = payload.columns[c.key];
    if (!col) return "";
    return `
      <div class="render-col ${c.cls}">
        <div class="render-head">
          <span class="lang">${c.name}（${esc(payload.state_label)} · n=${payload.n}）</span>
          <span class="path">${esc(col.label)}</span>
        </div>
        <div class="render-text">${esc(trimDisplay(col.text))}</div>
        <div class="render-params">${paramChips(col.params, "ok")}</div>
      </div>`;
  }).join("") + `</div>
  <div class="hint snapshot-hint">快照时间：${esc(payload.snapshot_at || "（无记录）")}；该对照不随当前现用稿变化。</div>`;
}

function revisionCardHtml(rev) {
  const status = rev.status;
  const actions = status === "pending" ? `
    <div class="rev-actions">
      <button type="button" class="btn accept small" data-action="accept" data-id="${esc(rev.id)}">✓ 入账（按现用稿校验）</button>
      <button type="button" class="btn danger small" data-action="show-reject" data-id="${esc(rev.id)}">退回并填写原因</button>
    </div>
    <div class="reject-form" data-reject-form="${esc(rev.id)}" hidden>
      <textarea data-reject-reason placeholder="退回原因（必填），例如：该修订改动了 n=2 已合格的 few 分支正文，请只补 one 分支链接"></textarea>
      <div class="rev-actions">
        <button type="button" class="btn danger small" data-action="confirm-reject" data-id="${esc(rev.id)}">确认退回</button>
        <button type="button" class="btn ghost small" data-action="cancel-reject" data-id="${esc(rev.id)}">取消</button>
      </div>
    </div>` : "";

  let decidedBlock = "";
  if (status === "rejected") {
    decidedBlock = `
      <div class="reject-reason-box"><b>退回原因：</b>${esc(rev.reason || "（未填写）")}</div>
      ${examplesHtml(rev.id, rev.examples)}
      <p class="hint" style="margin:8px 0 0">现用稿未被改动，上方「② 试显」仍可对现用稿任意状态 / 人数试显。</p>`;
  } else if (status === "accepted") {
    decidedBlock = `<div class="accept-info">✓ 该修订已入账并成为最新俄文现用稿（${esc(fmtTime(rev.decided_at))}）。${esc(rev.reason || "")}</div>`;
  }

  return `
  <article class="rev-card status-${status}" data-rev-id="${esc(rev.id)}">
    <div class="rev-head">
      <span class="rev-id">${esc(rev.id)}</span>
      <span class="status-badge">${esc(STATUS_LABEL[status] || status)}</span>
      <span class="rev-who">${esc(rev.author || "匿名译员")}</span>
      <span class="rev-tab" title="提交时的浏览器标签页标识">标签页 ${esc((rev.tab_id || "?").slice(-8))}</span>
      <span class="rev-time">${esc(fmtTime(rev.created_at))}</span>
    </div>
    ${rev.note ? `<p class="rev-note">📝 ${esc(rev.note)}</p>` : ""}
    <details>
      <summary>查看俄文修订全文（${(rev.ru || "").length} 字）</summary>
      <pre class="rev-text">${esc(rev.ru || "")}</pre>
    </details>
    ${gateBoxHtml(rev)}
    ${decidedBlock}
    ${actions}
  </article>`;
}

function renderRevisions(revisions) {
  const list = $("rev-list");
  if (!revisions.length) {
    list.innerHTML = `<div class="empty-rev">还没有修订提交。译员可在上方粘贴修订后的俄文文案并提交；打开多个标签页即可模拟不同译员同时提交，列表会自动同步。</div>`;
    return;
  }
  const sorted = [...revisions].sort((a, b) => (a.created_at < b.created_at ? 1 : -1));
  list.innerHTML = sorted.map(revisionCardHtml).join("");
}

function renderLedger(ledger) {
  const items = [...(ledger || [])].reverse().map((e) => {
    const detail = e.detail || {};
    let text = detail.message || "";
    if (!text) {
      text = Object.entries(detail).map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : v}`).join("，");
    }
    return `<li class="kind-${esc(e.kind)}">
      <span class="l-time">${esc(fmtTime(e.ts))}</span>
      <span class="l-kind">${esc(LEDGER_LABEL[e.kind] || e.kind)}</span>
      <span class="l-detail">${esc(text)}</span>
    </li>`;
  }).join("");
  $("ledger-list").innerHTML = items || `<li><span class="l-detail">暂无记录</span></li>`;
  $("footer-time").textContent = "页面时间 " + new Date().toLocaleString("zh-CN", { hour12: false });
}

function renderStateData(data, opts = {}) {
  const cur = data.current;
  if (opts.initial) {
    $("zh-text").value = cur.zh || "";
    $("ru-text").value = cur.ru || "";
    $("max-count").value = cur.max_count || 100000;
    if (cur.state) fillMapping(cur.state);
  }
  renderRevisions(data.revisions || []);
  renderLedger(data.ledger || []);
  if (data.report && !data.report.error && opts.renderReport !== false) {
    renderReport(data.report, opts.sourceLabel || "基于服务器现用稿的最新校检");
  }
  if (data.report && data.report.error) {
    toast("校检报告生成失败：" + data.report.error, "err");
  }
}

/* ------------------------------------------------------------- sync poll */
async function pollState() {
  if (pollInFlight) return;
  pollInFlight = true;
  try {
    const data = await api("/api/state");
    const cur = data.current;
    if (lastCurrentUpdatedAt && cur.updated_at !== lastCurrentUpdatedAt) {
      $("sync-banner-text").textContent =
        `现用稿已于 ${fmtTime(cur.updated_at)} 在其他标签页 / 操作中更新（${cur.updated_by || "未知来源"}）。`;
      $("sync-banner").classList.remove("hidden");
    }
    lastCurrentUpdatedAt = cur.updated_at;

    const sig = JSON.stringify((data.revisions || []).map((r) =>
      [r.id, r.status, r.decided_at, (r.reason || "").length, (r.examples || []).length]));
    if (sig !== revSignature) {
      revSignature = sig;
      renderRevisions(data.revisions || []);
      renderLedger(data.ledger || []);
    }
    $("health-dot").className = "dot ok";
    $("health-text").textContent = "服务正常";
  } catch (err) {
    $("health-dot").className = "dot bad";
    $("health-text").textContent = "后端不可达";
  } finally {
    pollInFlight = false;
  }
}

async function fullRefresh(sourceLabel) {
  const data = await api("/api/state");
  lastCurrentUpdatedAt = data.current.updated_at;
  revSignature = JSON.stringify((data.revisions || []).map((r) =>
    [r.id, r.status, r.decided_at, (r.reason || "").length, (r.examples || []).length]));
  $("sync-banner").classList.add("hidden");
  renderStateData(data, { initial: false, sourceLabel: sourceLabel || "基于服务器现用稿的最新校检" });
  return data;
}

/* ------------------------------------------------------------- actions */
async function checkEditor(save) {
  let maxCount;
  try { maxCount = maxCountValue(); } catch (e) { toast(e.message, "err"); return; }
  const zh = $("zh-text").value;
  const ru = $("ru-text").value;
  if (!zh.trim() || !ru.trim()) { toast("请先录入中俄两份文案", "err"); return; }
  const cfg = mappingFromInputs();
  const btn = save ? $("btn-save") : $("btn-check");
  btn.disabled = true;
  const msg = $("editor-msg");
  msg.className = "msg";
  msg.textContent = save ? "正在保存并校检…" : "正在校检…";
  try {
    if (save) {
      const body = { zh, ru, max_count: maxCount, actor: "校稿页编辑" };
      if (cfg) body.state_cfg = cfg;
      const data = await api("/api/current", { method: "PUT", body });
      $("max-count").value = data.current.max_count;
      renderReport(data.report, "已保存为现用稿并完成校检");
      msg.className = "msg ok";
      msg.textContent = `现用稿已保存（${fmtTime(data.current.updated_at)}），发现 ${data.report.summary.groups} 个差异组。`;
      toast("现用稿已保存", "ok");
      await pollState();
    } else {
      const body = { zh, ru, max_count: maxCount };
      if (cfg) body.state_cfg = cfg;
      const data = await api("/api/analyze", { method: "POST", body });
      if (data.report.parse.zh.ok && data.report.parse.ru.ok) {
        renderReport(data.report, "基于编辑器中尚未保存的内容");
        msg.className = "msg ok";
        msg.textContent = `校检完成：${data.report.summary.groups} 个差异组，${data.report.summary.ok} 个场景合格。`;
      } else {
        renderReport(data.report, "编辑器内容（含语法错误）");
        msg.className = "msg err";
        msg.textContent = "存在 ICU 语法错误，请查看文案上方的解析提示。";
      }
    }
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = "操作失败：" + err.message;
    if (err.data && err.data.parse_errors) {
      renderParseStatus({ parse: err.data.parse_errors });
    }
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
  }
}

async function submitRevision(ev) {
  ev.preventDefault();
  const ru = $("rev-ru").value;
  if (!ru.trim()) { toast("请先填写俄文修订内容", "err"); return; }
  const btn = ev.target.querySelector('button[type="submit"]');
  btn.disabled = true;
  const msg = $("rev-msg");
  msg.className = "msg";
  msg.textContent = "正在提交并做入账预检…";
  try {
    const data = await api("/api/revisions", {
      method: "POST",
      body: {
        ru,
        author: $("rev-author").value.trim(),
        note: $("rev-note").value.trim(),
        tab_id: TAB_ID,
      },
    });
    msg.className = "msg ok";
    const g = data.revision.gate || {};
    msg.textContent = g.accepted
      ? `已提交 ${data.revision.id}：预检可入账（修复 ${g.fixed_groups.length} 组），可在下方点「入账」。`
      : `已提交 ${data.revision.id}：预检提示可能被退回，请查看卡片中的原因与例。`;
    $("rev-note").value = "";
    toast("俄文修订已提交（标签页 " + TAB_ID.slice(-6) + "）", "ok");
    await pollState();
    // make sure the new card is visible
    const card = document.querySelector(`[data-rev-id="${data.revision.id}"]`);
    if (card) card.scrollIntoView({ behavior: "smooth", block: "center" });
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = "提交失败：" + err.message;
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
  }
}

async function acceptRevision(id, button) {
  button.disabled = true;
  try {
    const data = await api(`/api/revisions/${encodeURIComponent(id)}/accept`, { method: "POST" });
    toast(`修订 ${id} 已入账，俄文现用稿已更新`, "ok");
    $("ru-text").value = data.current.ru;
    $("max-count").value = data.current.max_count;
    renderReport(data.report, "修订入账后的最新现用稿校检");
    await fullRefresh("修订入账后的最新现用稿校检");
    $("revision-card").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) {
    button.disabled = false;
    if (err.status === 422 && err.data) {
      toast("入账被拦截，修订已按规则退回并附原因 / 示例", "err");
    } else {
      toast("入账失败：" + err.message, "err");
    }
    await pollState();
  }
}

async function confirmReject(id, card) {
  const ta = card.querySelector("[data-reject-reason]");
  const reason = ta.value.trim();
  if (!reason) { toast("退回必须填写原因", "err"); ta.focus(); return; }
  const btn = card.querySelector('[data-action="confirm-reject"]');
  btn.disabled = true;
  try {
    await api(`/api/revisions/${encodeURIComponent(id)}/reject`, {
      method: "POST", body: { reason },
    });
    toast(`修订 ${id} 已退回`, "ok");
    await pollState();
  } catch (err) {
    btn.disabled = false;
    toast("退回失败：" + err.message, "err");
  }
}

async function resetDemo() {
  if (!window.confirm("将清空所有修订与台账，并恢复内置的中俄演示文案，确定重置？")) return;
  try {
    const data = await api("/api/reset", { method: "POST" });
    lastCurrentUpdatedAt = data.current.updated_at;
    revSignature = "";
    $("zh-text").value = data.current.zh;
    $("ru-text").value = data.current.ru;
    $("max-count").value = data.current.max_count;
    renderStateData(data, { initial: true, sourceLabel: "重置后的演示现用稿校检" });
    toast("演示数据已重置", "ok");
  } catch (err) {
    toast("重置失败：" + err.message, "err");
  }
}

/* ------------------------------------------------------------- wiring */
function wire() {
  $("tab-badge").textContent = `本标签页 ${TAB_ID.slice(-8)}`;
  if (!$("rev-author").value) $("rev-author").value = "译员-" + TAB_ID.slice(-4);

  $("btn-check").addEventListener("click", () => checkEditor(false));
  $("btn-save").addEventListener("click", () => checkEditor(true));
  $("btn-reset").addEventListener("click", resetDemo);
  $("btn-reload-current").addEventListener("click", async () => {
    try {
      const data = await fullRefresh();
      $("zh-text").value = data.current.zh || "";
      $("ru-text").value = data.current.ru || "";
      $("max-count").value = data.current.max_count || 100000;
      if (data.current.state) fillMapping(data.current.state);
      toast("已载入其他标签页更新后的现用稿", "ok");
    } catch (err) {
      toast("载入失败：" + err.message, "err");
    }
  });

  // state segmented control
  $("state-seg").addEventListener("click", (ev) => {
    const btn = ev.target.closest(".seg-btn");
    if (!btn) return;
    trialState = btn.dataset.state;
    document.querySelectorAll("#state-seg .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
  });

  // count quick chips
  $("n-chips").addEventListener("click", (ev) => {
    const chip = ev.target.closest(".chip[data-n]");
    if (!chip) return;
    if (chip.dataset.n === "max") {
      $("trial-n").value = maxCountValueSafe();
    } else {
      $("trial-n").value = chip.dataset.n;
    }
  });

  $("btn-trial").addEventListener("click", runGlobalTrial);
  $("trial-n").addEventListener("keydown", (ev) => { if (ev.key === "Enter") runGlobalTrial(); });

  // group filters
  $("group-filters").addEventListener("click", (ev) => {
    const btn = ev.target.closest(".filter");
    if (!btn) return;
    groupFilter = btn.dataset.filter;
    document.querySelectorAll("#group-filters .filter").forEach((b) => b.classList.toggle("active", b === btn));
    renderGroups();
  });

  // group row trial buttons (delegated)
  $("groups").addEventListener("click", async (ev) => {
    const btn = ev.target.closest('[data-action="group-trial"]');
    if (!btn) return;
    const card = btn.closest(".group-card");
    const state = card.dataset.state;
    const input = card.querySelector(".group-n");
    const n = parseInt(input.value, 10);
    const box = card.querySelector(".group-render");
    if (!Number.isInteger(n) || n < 0 || n > 100000000) {
      box.hidden = false;
      box.innerHTML = `<div class="trial-error">人数需为 0–100000000 的整数</div>`;
      return;
    }
    btn.disabled = true;
    box.hidden = false;
    box.innerHTML = `<div class="empty-hint" style="padding:12px">正在试显…</div>`;
    try {
      const body = { state, n };
      const cfg = mappingFromInputs();
      if (cfg) body.state_cfg = cfg;
      const data = await api("/api/render", { method: "POST", body });
      box.innerHTML = renderColumnsHtml(data.render);
    } catch (err) {
      box.innerHTML = `<div class="trial-error">试显失败：${esc(err.message)}</div>`;
    } finally {
      btn.disabled = false;
    }
  });

  // revision form
  $("rev-form").addEventListener("submit", submitRevision);
  $("btn-fill-current-ru").addEventListener("click", () => {
    $("rev-ru").value = $("ru-text").value;
    toast("已填入编辑器中的俄文现用稿（若未保存，请先保存或确认内容）");
  });

  // revision list actions (delegated)
  $("rev-list").addEventListener("click", async (ev) => {
    const acceptBtn = ev.target.closest('[data-action="accept"]');
    if (acceptBtn) { acceptRevision(acceptBtn.dataset.id, acceptBtn); return; }

    const showBtn = ev.target.closest('[data-action="show-reject"]');
    if (showBtn) {
      const card = showBtn.closest(".rev-card");
      const form = card.querySelector(".reject-form");
      if (form) { form.hidden = false; const ta = form.querySelector("textarea"); ta.focus(); }
      return;
    }
    const cancelBtn = ev.target.closest('[data-action="cancel-reject"]');
    if (cancelBtn) {
      const card = cancelBtn.closest(".rev-card");
      const form = card.querySelector(".reject-form");
      if (form) { form.hidden = true; const ta = form.querySelector("textarea"); if (ta) ta.value = ""; }
      return;
    }
    const confirmBtn = ev.target.closest('[data-action="confirm-reject"]');
    if (confirmBtn) {
      const card = confirmBtn.closest(".rev-card");
      confirmReject(confirmBtn.dataset.id, card);
      return;
    }

    // Snapshot-backed example comparison on rejected revision cards.
    const exBtn = ev.target.closest('[data-action="example-render"]');
    if (exBtn) {
      const item = exBtn.closest(".example-item");
      const nInput = item.querySelector("[data-ex-n]");
      const n = parseInt(nInput.value, 10);
      const box = item.querySelector(".ex-render");
      if (!Number.isInteger(n) || n < 0 || n > 100000000) {
        box.hidden = false;
        box.innerHTML = `<div class="trial-error">人数需为 0–100000000 的整数</div>`;
        return;
      }
      exBtn.dataset.n = String(n);
      exBtn.disabled = true;
      box.hidden = false;
      box.innerHTML = `<div class="empty-hint" style="padding:12px">正在按入账当时的现用稿快照渲染…</div>`;
      try {
        const data = await api(
          `/api/revisions/${encodeURIComponent(exBtn.dataset.revId)}/example_render`,
          { method: "POST", body: { state: exBtn.dataset.state, n } },
        );
        box.innerHTML = snapshotColumnsHtml(data);
      } catch (err) {
        box.innerHTML = `<div class="trial-error">对照渲染失败：${esc(err.message)}</div>`;
      } finally {
        exBtn.disabled = false;
      }
    }
  });
}

function maxCountValueSafe() {
  const v = parseInt($("max-count").value, 10);
  return Number.isInteger(v) && v >= 0 && v <= 100000000 ? v : 100000;
}

async function init() {
  wire();
  $("footer-time").textContent = "页面加载 " + new Date().toLocaleString("zh-CN", { hour12: false });
  try {
    const data = await api("/api/health");
    $("health-dot").className = "dot ok";
    $("health-text").textContent = "服务正常";
  } catch (_) {
    $("health-dot").className = "dot bad";
    $("health-text").textContent = "后端不可达";
  }
  try {
    const data = await api("/api/state");
    lastCurrentUpdatedAt = data.current.updated_at;
    revSignature = JSON.stringify((data.revisions || []).map((r) =>
      [r.id, r.status, r.decided_at, (r.reason || "").length, (r.examples || []).length]));
    renderStateData(data, { initial: true });
    // default trial count to the headline example when seed report exists
    const first = data.report && data.report.groups && data.report.groups[0];
    if (first) $("trial-n").value = first.example_n;
  } catch (err) {
    toast("无法加载校稿数据：" + err.message, "err");
  }
  setInterval(pollState, 4000);
}

document.addEventListener("DOMContentLoaded", init);
