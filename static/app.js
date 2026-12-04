"use strict";

const SCREENS = [
  "transfer_form",
  "success",
  "medium_card",
  "cancelled",
  "blocked",
  "dialing",
  "conversation",
  "reconfirm",
  "delayed",
  "delay_check",
  "delay_yes",
  "delay_no",
  "delay_reconfirm",
  "auto_cancelled",
  "care_call",
  "recheck",
  "recheck_result",
  "handoff",
];

// 「輸入中」至少顯示的時間（毫秒），Mock 回應很快時也看得到提示
const MIN_TYPING_MS = 700;

let lastState = null;
let pendingReply = null; // 送出後、回應前的使用者文字（回覆或貼上）
let pendingKind = null; // "reply" | "paste"
let lastChatKey = "";
let lastDelayedKey = "";
let last165Key = "";
// 後台：專員已按「結束通話」、等待記錄結果的轉帳（只影響後台按鈕顯示）
const careCallEnded = {};
// 後台分頁與營運 KPI、收款端監控（內容沒變時不重畫，避免每秒輪詢造成閃爍）
const LEVEL_NAMES = { LOW: "低風險", MEDIUM: "中風險", HIGH: "高風險", BLOCK: "直接擋下" };
let lastKpiKey = "";
let lastMuleKey = "";
let lastPayeeKey = "";
let chatNeedsScroll = false;

async function api(path, body) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : null,
  });
  if (!res.ok) {
    let detail = "操作失敗";
    try {
      const j = await res.json();
      if (j && j.detail) detail = j.detail;
    } catch (e) { /* ignore */ }
    alert(detail);
    throw new Error(detail);
  }
  return res.json();
}

async function getState() {
  const res = await fetch("/api/state");
  return res.json();
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function showScreen(code) {
  SCREENS.forEach((s) => {
    const el = document.getElementById("screen-" + s);
    if (el) el.classList.toggle("hidden", s !== code);
  });
}

let lastFormKey = "";

function fillForm(state) {
  if (!state || !state.form) return;
  document.getElementById("f-to").value = state.form.to_account || "";
  document.getElementById("f-amount").value = state.form.amount || "";
  document.getElementById("f-purpose").value = state.form.purpose || "";
  updatePayeeHint();
}

function renderForm(state) {
  // 只在換情境（表單內容改變）時帶入，避免每秒輪詢蓋掉使用者在 App 裡選的收款人或打的字
  const key = String(state.scenario_id) + JSON.stringify(state.form);
  if (key === lastFormKey) return;
  lastFormKey = key;
  fillForm(state);
}

function textOr(value, fallback) {
  if (value === null || value === undefined) return fallback;
  const s = String(value).trim();
  return s ? s : fallback;
}

function fmtTime(iso) {
  return iso ? String(iso).replace("T", " ") : "—";
}

// 後台「每輪分析」：使用 GET /api/state 的 back_office.analysis.turns（任務 13.1）
function renderTurns(rows) {
  const box = document.getElementById("bo-turns");
  box.innerHTML = "";
  if (!rows || !rows.length) {
    box.textContent = "—";
    return;
  }
  rows.forEach((t) => {
    const card = document.createElement("div");
    card.className = "bo-turn" + (t.hit_165 ? " bo-turn-hit" : "") + (t.is_fallback ? " bo-turn-fallback" : "");

    const head = document.createElement("div");
    head.className = "bo-turn-head";
    const title = document.createElement("span");
    title.textContent = t.label;
    head.appendChild(title);
    if (t.is_fallback) {
      const tag = document.createElement("span");
      tag.className = "tag-fallback";
      tag.textContent = "備援回覆";
      head.appendChild(tag);
    }
    card.appendChild(head);

    const lines = [
      ["詐騙類型", textOr(t.scam_type, "—")],
      ["階段", textOr(t.stage, "—")],
      ["猜測的下一步", textOr(t.guessed_next_step, "無")],
      ["紅旗", t.red_flags && t.red_flags.length ? t.red_flags.join("、") : "—"],
      ["信心值", t.confidence === null || t.confidence === undefined ? "—" : Number(t.confidence).toFixed(2)],
    ];
    if (t.kind === "paste") {
      lines.push(["165 比對", t.hit_165 ? "命中：" + t.matched_line_ids.join("、") : "未命中"]);
    }
    lines.forEach(([label, value]) => {
      const line = document.createElement("div");
      line.className = "bo-turn-line";
      line.textContent = label + "：" + value;
      card.appendChild(line);
    });
    box.appendChild(card);
  });
}

function renderRules(risk) {
  const ul = document.getElementById("bo-rules");
  ul.innerHTML = "";
  const rules = risk ? risk.rules || [] : [];
  if (!rules.length) {
    const li = document.createElement("li");
    li.className = "muted";
    li.textContent = risk ? "沒有命中任何規則" : "—";
    ul.appendChild(li);
    return;
  }
  rules.forEach((r) => {
    const li = document.createElement("li");
    li.className = r.code === "名單" ? "rule-watchlist" : "";
    const code = document.createElement("span");
    code.className = "rule-code";
    code.textContent = r.code;
    li.appendChild(code);
    const name = document.createElement("span");
    name.textContent = r.name + (r.weight !== null && r.weight !== undefined ? "（+" + r.weight + "）" : "（直接擋下）");
    li.appendChild(name);
    ul.appendChild(li);
  });
}

function renderSecondOpinion(so) {
  const box = document.getElementById("bo-so");
  box.innerHTML = "";
  if (!so) {
    box.textContent = "—（按下「確認轉帳」後顯示）";
    return;
  }
  if (!so.available) {
    const msg = document.createElement("div");
    msg.className = "so-unavailable";
    msg.textContent = so.message || "模型第二意見無法提供";
    box.appendChild(msg);
    const detail = document.createElement("div");
    detail.className = "bo-turn-line";
    detail.textContent = (so.status || "模型未載入") + (so.detail ? "：" + so.detail : "");
    box.appendChild(detail);
    const note = document.createElement("div");
    note.className = "bo-turn-line muted";
    note.textContent = "風險等級與流程只看規則評分，不受影響。";
    box.appendChild(note);
    return;
  }
  const row = document.createElement("div");
  row.className = "bo-score-row";
  const score = document.createElement("div");
  score.className = "bo-score-mid";
  score.textContent = so.score + " 分";
  row.appendChild(score);
  const badge = document.createElement("span");
  badge.className = "level-badge level-" + so.level;
  badge.textContent = so.level;
  row.appendChild(badge);
  if (so.needs_manual_review) {
    const tag = document.createElement("span");
    tag.className = "tag-review";
    tag.textContent = so.manual_review_label || "建議人工複查";
    row.appendChild(tag);
  }
  box.appendChild(row);

  const title = document.createElement("div");
  title.className = "bo-label";
  title.textContent = "貢獻最大的 3 個特徵（pred_contrib）";
  box.appendChild(title);
  const ul = document.createElement("ol");
  ul.className = "reasons";
  (so.top_features || []).forEach((f) => {
    const li = document.createElement("li");
    const v = Number(f.contribution);
    li.textContent = f.name + "（" + (v >= 0 ? "+" : "") + v.toFixed(3) + "）";
    ul.appendChild(li);
  });
  box.appendChild(ul);

  if (so.comparison_note) {
    const note = document.createElement("div");
    note.className = "bo-turn-line";
    note.textContent = so.comparison_note;
    box.appendChild(note);
  }
  const note = document.createElement("div");
  note.className = "bo-turn-line muted";
  note.textContent = so.note || "";
  box.appendChild(note);
}

function renderCareLog(calls) {
  const box = document.getElementById("bo-care-log");
  box.innerHTML = "";
  if (!calls || !calls.length) {
    box.textContent = "—";
    return;
  }
  calls.forEach((c) => {
    const line = document.createElement("div");
    line.className = "bo-turn-line";
    line.textContent = fmtTime(c.sim_time) + "：" + c.result;
    box.appendChild(line);
  });
}

function render165(state) {
  const hits = state.hits_165 || [];
  document.getElementById("bo-paste-count").textContent = state.conversation
    ? state.paste_count + " / " + state.conversation.paste_limit
    : "—";
  const key = JSON.stringify(hits);
  if (key === last165Key) return;
  last165Key = key;
  const box = document.getElementById("bo-165");
  box.innerHTML = "";
  if (!hits.length) {
    box.textContent = "—";
    return;
  }
  hits.forEach((h) => {
    const flag = document.createElement("div");
    flag.className = "flag-165";
    flag.textContent = "165 命中紅旗：" + h.line_ids.join("、") + "（貼上第 " + h.paste_no + " 則）";
    box.appendChild(flag);
  });
}

function makeButton(label, className, onClick) {
  const b = document.createElement("button");
  b.className = className;
  b.textContent = label;
  b.addEventListener("click", onClick);
  return b;
}

function renderDelayedList(state) {
  const list = state.delayed_list || [];
  const key = JSON.stringify(list) + JSON.stringify(careCallEnded) + JSON.stringify(state.care_call_results);
  if (key === lastDelayedKey) return;
  lastDelayedKey = key;

  const box = document.getElementById("bo-delayed");
  box.innerHTML = "";
  if (!list.length) {
    box.textContent = "—";
    return;
  }
  list.forEach((d) => {
    const card = document.createElement("div");
    card.className = "bo-delay-card";

    const head = document.createElement("div");
    head.className = "bo-turn-head";
    head.textContent = d.to_account + " ・ " + Number(d.amount).toLocaleString("zh-TW") + " 元";
    card.appendChild(head);

    const lines = [
      ["詐騙類型", textOr(d.scam_type, "—")],
      ["猜測的下一步", textOr(d.guessed_next_step, "無")],
      ["確認時間", fmtTime(d.confirm_time)],
      ["自動取消時間", fmtTime(d.auto_cancel_time)],
    ];
    lines.forEach(([label, value]) => {
      const line = document.createElement("div");
      line.className = "bo-turn-line";
      line.textContent = label + "：" + value;
      card.appendChild(line);
    });

    const reasonsTitle = document.createElement("div");
    reasonsTitle.className = "bo-turn-line";
    reasonsTitle.textContent = "理由：";
    card.appendChild(reasonsTitle);
    const ul = document.createElement("ul");
    ul.className = "reasons";
    (d.reasons || []).forEach((r) => {
      const li = document.createElement("li");
      li.textContent = r;
      ul.appendChild(li);
    });
    card.appendChild(ul);

    if (d.agent_confirmed_scam) {
      const flag = document.createElement("div");
      flag.className = "flag-165";
      flag.textContent = "專員已確認這很可能是詐騙";
      card.appendChild(flag);
    }
    (d.care_calls || []).forEach((c) => {
      const line = document.createElement("div");
      line.className = "bo-turn-line";
      line.textContent = "關懷電話（" + fmtTime(c.sim_time) + "）：" + c.result;
      card.appendChild(line);
    });

    // 專員只能撥打關懷電話與記錄結果；沒有任何送出轉帳的按鈕（需求 16.4）
    const actions = document.createElement("div");
    actions.className = "bo-actions";
    if (!d.care_call_active) {
      actions.appendChild(
        makeButton("撥打關懷電話", "secondary small-btn", async () => {
          delete careCallEnded[d.transfer_id];
          await api("/api/backoffice/care-call", { transfer_id: d.transfer_id });
          await refresh();
        })
      );
    } else if (!careCallEnded[d.transfer_id]) {
      const note = document.createElement("div");
      note.className = "bo-turn-line";
      note.textContent = "通話中（手機顯示來電驗證畫面）";
      actions.appendChild(note);
      actions.appendChild(
        makeButton("結束通話", "secondary small-btn", async () => {
          careCallEnded[d.transfer_id] = true;
          lastDelayedKey = "";
          renderDelayedList(lastState || state);
        })
      );
    } else {
      const note = document.createElement("div");
      note.className = "bo-turn-line";
      note.textContent = "請記錄通話結果：";
      actions.appendChild(note);
      (state.care_call_results || []).forEach((result) => {
        actions.appendChild(
          makeButton(result, "secondary small-btn", async () => {
            await api("/api/backoffice/care-call/result", { transfer_id: d.transfer_id, result: result });
            delete careCallEnded[d.transfer_id];
            await refresh();
          })
        );
      });
    }
    card.appendChild(actions);
    box.appendChild(card);
  });
}

// -- 後台分頁 -----------------------------------------------------------------

function selectTab(name) {
  document.querySelectorAll(".bo-tab").forEach((tab) => {
    const active = tab.dataset.tab === name;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", active ? "true" : "false");
  });
  document.querySelectorAll(".bo-pane").forEach((pane) => {
    pane.classList.toggle("hidden", pane.id !== "bo-pane-" + name);
  });
}

// -- 營運 KPI -------------------------------------------------------------------

function fmtInt(n) {
  return Number(n || 0).toLocaleString("zh-TW");
}

function fmtPct(rate) {
  return rate === null || rate === undefined ? "—" : Math.round(rate * 100) + "%";
}

function kpiTile(label, value, sub) {
  const tile = document.createElement("div");
  tile.className = "kpi-tile";
  const l = document.createElement("div");
  l.className = "kpi-label";
  l.textContent = label;
  const v = document.createElement("div");
  v.className = "kpi-value";
  v.textContent = value;
  const s = document.createElement("div");
  s.className = "kpi-sub";
  s.textContent = sub;
  tile.append(l, v, s);
  return tile;
}

function renderSegBar(k) {
  const bar = document.getElementById("kpi-seg");
  const legend = document.getElementById("kpi-seg-legend");
  bar.innerHTML = "";
  legend.innerHTML = "";
  const order = ["LOW", "MEDIUM", "HIGH", "BLOCK"];
  const parts = [];
  order.forEach((lv) => {
    const n = k.by_level[lv] || 0;
    const share = k.total ? Math.round((n / k.total) * 100) : 0;
    const text = LEVEL_NAMES[lv] + " " + n + " 筆" + (k.total ? "（" + share + "%）" : "");
    parts.push(text);
    if (n > 0) {
      const seg = document.createElement("div");
      seg.className = "seg-part seg-" + lv;
      seg.style.flexGrow = String(n);
      seg.title = text;
      bar.appendChild(seg);
    }
    const key = document.createElement("span");
    key.className = "seg-key";
    const sw = document.createElement("span");
    sw.className = "seg-swatch seg-" + lv;
    key.append(sw, document.createTextNode(text));
    legend.appendChild(key);
  });
  bar.classList.toggle("seg-empty", !k.total);
  bar.setAttribute("aria-label", "風險等級分布：" + parts.join("、"));
}

const LEVEL_ORDER = ["LOW", "MEDIUM", "HIGH", "BLOCK"];
const OUTCOME_COLS = [
  ["sent", "送出"],
  ["cancelled", "取消"],
  ["blocked", "擋下"],
  ["open", "待決定"],
];

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = text;
  return n;
}

function levelChip(level) {
  return el("span", "lv-chip lv-chip-" + level, LEVEL_NAMES[level] || level);
}

function tableHead(table, cols) {
  const tr = el("tr");
  cols.forEach(([text, cls]) => tr.appendChild(el("th", cls || "", text)));
  const thead = el("thead");
  thead.appendChild(tr);
  table.appendChild(thead);
  const tbody = el("tbody");
  table.appendChild(tbody);
  return tbody;
}

function renderKpiHero(k) {
  const box = document.getElementById("kpi-hero");
  box.innerHTML = "";
  const a = k.amounts;
  const o = k.outcomes || {};
  const blocked = LEVEL_ORDER.reduce((s, lv) => s + ((o[lv] || {}).blocked || 0), 0);
  const cancelled = LEVEL_ORDER.reduce((s, lv) => s + ((o[lv] || {}).cancelled || 0), 0);
  const value = el("div", "kpi-hero-value");
  value.append(el("span", "", fmtInt(a.protected)), el("span", "kpi-unit", "元"));
  const sub = k.total
    ? "擋下 " + blocked + " 筆、取消 " + cancelled + " 筆的金額。已送出 " + fmtInt(a.sent) + " 元" +
      (a.pending ? "，待決定 " + fmtInt(a.pending) + " 元" : "")
    : "還沒有評估過的轉帳";
  box.append(el("div", "kpi-label", "守住的金額"), value, el("div", "kpi-sub", sub));
}

function renderOutcomeTable(k) {
  const table = document.getElementById("kpi-outcomes");
  table.innerHTML = "";
  const body = tableHead(table, [["等級"], ["筆數", "num"]].concat(OUTCOME_COLS.map(([, t]) => [t, "num"])));
  const o = k.outcomes || {};
  LEVEL_ORDER.forEach((lv) => {
    const row = o[lv] || { total: 0 };
    const tr = el("tr", row.total ? "" : "is-zero");
    const name = el("td");
    name.appendChild(levelChip(lv));
    tr.append(name, el("td", "num strong", String(row.total || 0)));
    OUTCOME_COLS.forEach(([key]) => tr.appendChild(el("td", "num", row[key] ? String(row[key]) : "—")));
    body.appendChild(tr);
  });
}

function renderMechTable(k) {
  const table = document.getElementById("kpi-mech");
  table.innerHTML = "";
  const body = tableHead(table, [["機制"], ["適用"], ["使用", "num"], ["結果"]]);
  const rc = k.recheck || { count: 0 };
  const c = k.conversation;
  const ho = k.handoff || { count: 0 };
  const d = k.delay;
  const b = k.block || { count: 0 };
  const rows = [
    [
      "幫我確認一下",
      ["MEDIUM"],
      rc.count,
      "筆",
      "等級提高 " + rc.raised + "、降低 " + rc.lowered,
    ],
    [
      "一分鐘對話",
      ["HIGH"],
      c.entered,
      "次",
      c.entered
        ? "平均 " + c.avg_rounds + " 輪・165 命中 " + c.hits_165 + " 次・備援回覆 " + fmtPct(c.fallback_rate)
        : "",
    ],
    [
      "轉接專員",
      ["MEDIUM", "HIGH"],
      ho.count,
      "次",
      "確認詐騙 " + ho.scam + "、沒有問題 " + ho.ok + "、未接通 " + ho.no_answer + "；之後取消 " + ho.cancelled + " 筆",
    ],
    [
      "延後 24 小時",
      ["MEDIUM", "HIGH"],
      d.delayed,
      "筆",
      "之後取消 " + d.cancelled + "、自動取消 " + d.auto_cancelled + "、送出 " + d.sent + "、延後中 " + d.open +
        (d.care_calls ? "；關懷電話 " + d.care_calls + " 通" : ""),
    ],
    [
      "警示帳戶擋下",
      ["BLOCK"],
      b.count,
      "筆",
      "使用者通報收款人 " + b.reported + " 筆",
    ],
  ];
  rows.forEach(([name, levels, count, unit, result]) => {
    const tr = el("tr", count ? "" : "is-zero");
    const lv = el("td", "lv-cell");
    levels.forEach((l) => lv.appendChild(levelChip(l)));
    tr.append(
      el("td", "strong", name),
      lv,
      el("td", "num strong", count ? count + " " + unit : "—"),
      el("td", "muted-cell", count ? result : "還沒有用到")
    );
    body.appendChild(tr);
  });
}

function renderLogTable(k) {
  const table = document.getElementById("kpi-log");
  table.innerHTML = "";
  const body = tableHead(table, [["編號"], ["模擬時間"], ["使用者"], ["金額", "num"], ["等級"], ["經過"], ["結果"]]);
  const log = k.log || [];
  if (!log.length) {
    const tr = el("tr", "is-zero");
    const td = el("td", "", "還沒有轉帳。按情境按鈕、在手機上「確認轉帳」後會出現在這裡。");
    td.colSpan = 7;
    tr.appendChild(td);
    body.appendChild(tr);
    return;
  }
  log.forEach((r) => {
    const tr = el("tr");
    const lv = el("td", "lv-cell");
    lv.appendChild(levelChip(r.level));
    if (r.final_level && r.final_level !== r.level) {
      lv.append(el("span", "lv-arrow", "→"), levelChip(r.final_level));
    }
    const steps = el("td", "steps-cell");
    r.steps.forEach((s, i) => {
      if (i) steps.appendChild(el("span", "step-sep", "›"));
      steps.appendChild(el("span", "step", s));
    });
    const out = el("td");
    out.appendChild(el("span", "out-pill out-" + r.outcome, r.status_label));
    tr.append(
      el("td", "mono", r.ref),
      el("td", "mono", (r.sim_time || "").replace("T", " ").slice(5, 16)),
      el("td", "", r.owner || "—"),
      el("td", "num", fmtInt(r.amount)),
      lv,
      steps,
      out
    );
    body.appendChild(tr);
  });
}

function renderKpiPayee(k) {
  const box = document.getElementById("kpi-payee");
  box.innerHTML = "";
  const m = k.mule || {};
  const items = [
    ["疑似人頭帳戶", fmtInt(m.needs_review) + " 個", "未列警示、建議人工審查"],
    ["觀察中", fmtInt(m.watch) + " 個", "有異常跡象，持續觀察"],
    ["使用者通報", fmtInt(m.reports) + " 次", "擋下後使用者通報的收款人"],
  ];
  items.forEach(([label, value, sub]) => box.appendChild(kpiTile(label, value, sub)));
  const link = el("button", "small-link kpi-link", "看收款端監控 →");
  link.type = "button";
  link.addEventListener("click", () => selectTab("mule"));
  box.appendChild(link);
}

function renderKpi(k) {
  if (!k) return;
  const key = JSON.stringify(k);
  if (key === lastKpiKey) return;
  lastKpiKey = key;

  renderKpiHero(k);
  const grid = document.getElementById("kpi-grid");
  grid.innerHTML = "";
  const tiles = [
    ["評估筆數", fmtInt(k.total) + " 筆", "每按一次「確認轉帳」算一筆"],
    [
      "打擾率",
      fmtPct(k.interrupted.rate),
      k.total ? k.total + " 筆中 " + k.interrupted.count + " 筆需要使用者多一步" : "還沒有資料",
    ],
    [
      "警示後仍送出",
      fmtPct(k.warned.sent_rate),
      k.warned.decided
        ? "中、高風險已決定 " + k.warned.decided + " 筆中 " + k.warned.sent + " 筆送出"
        : "中、高風險還沒有最後決定",
    ],
  ];
  tiles.forEach(([label, value, sub]) => grid.appendChild(kpiTile(label, value, sub)));
  renderSegBar(k);
  renderOutcomeTable(k);
  renderMechTable(k);
  renderLogTable(k);
  renderKpiPayee(k);
}

// -- 收款端監控：人頭帳戶偵測 ----------------------------------------------------

function muleBadge(m) {
  const badge = document.createElement("span");
  badge.className = "level-badge level-" + m.level;
  badge.textContent = m.level_label;
  return badge;
}

function muleMeter(m) {
  const track = document.createElement("div");
  track.className = "meter meter-" + m.level;
  track.setAttribute("role", "img");
  track.setAttribute("aria-label", "人頭帳戶分數 " + m.score + " / 100");
  const fill = document.createElement("div");
  fill.className = "meter-fill fill-" + m.level;
  fill.style.width = m.score + "%";
  track.appendChild(fill);
  return track;
}

function muleRecommendation(m) {
  const rec = document.createElement("div");
  rec.className = "mule-rec" + (m.needs_review ? " review" : "");
  if (m.is_watchlisted) {
    const tag = document.createElement("span");
    tag.className = "tag-watchlisted";
    tag.textContent = m.recommendation;
    rec.appendChild(tag);
  } else {
    rec.textContent = "處理建議：" + m.recommendation;
  }
  return rec;
}

function muleReasons(m, limit) {
  const ul = document.createElement("ul");
  ul.className = "reasons";
  const reasons = m.reasons || [];
  if (!reasons.length) {
    const li = document.createElement("li");
    li.className = "muted";
    li.textContent = "沒有命中任何規則";
    ul.appendChild(li);
    return ul;
  }
  const shown = limit ? reasons.slice(0, limit) : reasons;
  shown.forEach((r) => {
    const li = document.createElement("li");
    li.textContent = r;
    ul.appendChild(li);
  });
  if (limit && reasons.length > limit) {
    const li = document.createElement("li");
    li.className = "muted";
    li.textContent = "另有 " + (reasons.length - limit) + " 條（見「收款端監控」分頁）";
    ul.appendChild(li);
  }
  return ul;
}

function renderMule(mule) {
  if (!mule) return;
  const count = document.getElementById("bo-mule-count");
  count.textContent = mule.needs_review_count ? String(mule.needs_review_count) : "";
  count.classList.toggle("hidden", !mule.needs_review_count);

  const key = JSON.stringify(mule);
  if (key === lastMuleKey) return;
  lastMuleKey = key;

  const box = document.getElementById("mule-list");
  box.innerHTML = "";
  (mule.accounts || []).forEach((m) => {
    const card = document.createElement("div");
    card.className = "mule-card" + (m.account_id === mule.current_account ? " current" : "");

    const head = document.createElement("div");
    head.className = "mule-head";
    const id = document.createElement("span");
    id.className = "mule-id";
    id.textContent = m.account_id;
    const profile = document.createElement("span");
    profile.className = "mule-profile";
    profile.textContent = "申報身分：" + m.declared_profile;
    head.append(id, profile);
    if (m.account_id === mule.current_account) {
      const tag = document.createElement("span");
      tag.className = "tag-current";
      tag.textContent = "本筆收款帳戶";
      head.appendChild(tag);
    }
    const score = document.createElement("span");
    score.className = "mule-score";
    score.textContent = m.score + " 分";
    head.append(score, muleBadge(m));

    card.append(head, muleMeter(m), muleReasons(m, 0), muleRecommendation(m));
    if (m.reports) {
      // 使用者通報只是附註，不改變分數
      card.appendChild(
        el("div", "mule-reports", "使用者通報 " + m.reports + " 次（" + m.report_channels.join("、") + "）・不計入分數")
      );
    }
    box.appendChild(card);
  });
}

function renderPayeeCheck(mule) {
  const box = document.getElementById("bo-payee-check");
  const current = mule ? mule.current : null;
  const key = JSON.stringify([mule ? mule.current_account : null, current]);
  if (key === lastPayeeKey) return;
  lastPayeeKey = key;
  box.innerHTML = "";
  if (!mule || !mule.current_account) {
    box.textContent = "—";
    return;
  }
  if (!current) {
    box.textContent = mule.current_account + "：沒有這個收款帳戶的收款端資料";
    return;
  }
  const head = document.createElement("div");
  head.className = "mule-head";
  const id = document.createElement("span");
  id.className = "mule-id";
  id.textContent = current.account_id;
  const profile = document.createElement("span");
  profile.className = "mule-profile";
  profile.textContent = "申報身分：" + current.declared_profile;
  const score = document.createElement("span");
  score.className = "mule-score";
  score.textContent = current.score + " 分";
  head.append(id, profile, score, muleBadge(current));
  box.append(head, muleMeter(current), muleReasons(current, 3), muleRecommendation(current));
}

function renderBackOffice(state) {
  const bo = state.back_office || {};
  renderKpi(bo.kpi || null);
  renderMule(bo.mule || null);
  renderPayeeCheck(bo.mule || null);
  renderBoHandoff(bo);
  renderRescore(bo);
  const risk = bo.risk || null;
  document.getElementById("bo-score").textContent = risk ? risk.score : "—";
  const levelEl = document.getElementById("bo-level");
  levelEl.textContent = risk ? risk.level + " " + (risk.level_label || "") : "—";
  levelEl.className = "level-badge" + (risk ? " level-" + risk.level : "");
  renderRules(risk);

  document.getElementById("bo-reason-count").textContent = risk ? risk.reason_count : 0;
  const reasonsEl = document.getElementById("bo-reasons");
  reasonsEl.innerHTML = "";
  if (risk && risk.reasons.length) {
    risk.reasons.forEach((r) => {
      const li = document.createElement("li");
      li.textContent = r;
      reasonsEl.appendChild(li);
    });
  }

  const final = bo.final_decision || {};
  document.getElementById("bo-final").textContent = textOr(final.choice_label, "—");
  document.getElementById("bo-status").textContent = textOr(final.status_label, "—");

  const an = bo.analysis || {};
  document.getElementById("bo-rounds").textContent = an.entered ? an.rounds + " / " + an.max_rounds : "未進入對話";
  document.getElementById("bo-scam-type").textContent = an.entered ? textOr(an.current_scam_type, "—") : "—";
  document.getElementById("bo-stage").textContent = an.entered ? textOr(an.current_stage, "—") : "—";
  const guessText = an.entered ? textOr(an.guessed_next_step, "無") : "—";
  const guessEl = document.getElementById("bo-guess");
  guessEl.textContent = guessText;
  guessEl.classList.toggle("empty", guessText === "—" || guessText === "無");
  renderTurns(an.turns || []);
  render165(state);
  renderDelayedList(state);
  renderCareLog(bo.care_calls || []);
  renderSecondOpinion(bo.second_opinion || null);
}

// =============================================================================
// 行動銀行 App：頁面切換、首頁、帳戶、收款人選單（只在前端，不影響守門員流程）
// =============================================================================

// 線條圖示（24×24，stroke）
const ICONS = {
  home: "M3 11l9-8 9 8v9a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z",
  transfer: "M4 8h14l-4-4M20 16H6l4 4",
  bell: "M18 16v-5a6 6 0 0 0-12 0v5l-2 2h16zM10 21h4",
  user: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21a8 8 0 0 1 16 0",
  wallet: "M3 7h18v13H3zM3 7l3-3h12l3 3M16 14h2",
  receipt: "M6 3h12v18l-3-2-3 2-3-2-3 2zM9 8h6M9 12h6",
  card: "M3 6h18v12H3zM3 10h18M7 15h4",
  globe: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18",
  clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2",
  shield: "M12 3l7 3v5c0 4.5-3 8.3-7 10-4-1.7-7-5.5-7-10V6zM9 12l2 2 4-4",
  grid: "M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z",
  list: "M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01",
  star: "M12 3l2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3 6.5 20.2l1-6.2L3 9.6l6.2-.9z",
  phone: "M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z",
  eye: "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  back: "M15 18l-6-6 6-6",
  chevron: "M9 6l6 6-6 6",
  lock: "M5 11h14v10H5zM8 11V7a4 4 0 0 1 8 0v4",
  gauge: "M4 18a8 8 0 1 1 16 0M12 18l4-6",
  device: "M7 2h10v20H7zM11 18h2",
  calendar: "M4 5h16v16H4zM4 10h16M8 3v4M16 3v4",
  pause: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM10 9v6M14 9v6",
  chat: "M21 12a8 8 0 0 1-11.6 7.1L4 20.5l1.4-4.9A8 8 0 1 1 21 12z",
  sliders: "M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1M15 4v4M9 10v4M17 16v4",
  chart: "M4 20V10M10 20V4M16 20v-7M22 20H2",
  close: "M6 6l12 12M18 6L6 18",
};

function paintIcon(el) {
  if (el.dataset.painted) return;
  const d = ICONS[el.dataset.icon];
  if (!d) return;
  el.innerHTML =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' + d + '"/></svg>';
  el.dataset.painted = "1";
}

function paintIcons(root) {
  (root || document).querySelectorAll("i.ic[data-icon]").forEach(paintIcon);
}

function makeIcon(name) {
  const i = document.createElement("i");
  i.className = "ic";
  i.dataset.icon = name;
  paintIcon(i);
  return i;
}

const APP_PAGES = {
  home: "page-home",
  transfer_menu: "page-transfer_menu",
  transfer: "screen-transfer_form",
  payees: "page-payees",
  accounts: "page-accounts",
  more: "page-more",
  security: "page-security",
  guard: "page-guard",
  limits: "page-limits",
  notices: "page-notices",
  me: "page-me",
};
const TAB_PAGES = ["home", "transfer_menu", "notices", "me"];
// 守門員流程結束（或延後中）時，使用者可以按「完成／回首頁」回到 App
const LEAVABLE_SCREENS = new Set(["success", "cancelled", "blocked", "auto_cancelled", "delayed"]);

let navStack = ["home"];
let navOverride = false; // true：後端畫面已結束，使用者選擇回到 App
let balanceHidden = false;
let lastAppKey = "";
let toastTimer = null;

function currentPage() {
  return navStack[navStack.length - 1];
}

function inAppMode(state) {
  if (!state) return false;
  if (state.screen === "transfer_form") return true;
  if (!LEAVABLE_SCREENS.has(state.screen)) {
    navOverride = false;
    return false;
  }
  return navOverride;
}

function renderPhone(state) {
  const app = inAppMode(state);
  const page = currentPage();
  document
    .querySelectorAll("#phone-screen > .screen, #phone-screen > .app-page")
    .forEach((el) => el.classList.add("hidden"));
  const screen = state.screen === "recheck_result" && Date.now() < holdRecheckUntil ? "recheck" : state.screen;
  const el = document.getElementById(app ? APP_PAGES[page] : "screen-" + screen);
  if (el) el.classList.remove("hidden");
  const showTabs = app && TAB_PAGES.includes(page);
  document.getElementById("tabbar").classList.toggle("hidden", !showTabs);
  document.querySelectorAll(".tabbar .tab").forEach((t) => {
    t.classList.toggle("active", t.dataset.tabNav === page);
  });
}

function afterNav() {
  document.getElementById("phone-screen").scrollTop = 0;
  if (lastState) renderPhone(lastState);
}

function navTo(page) {
  navStack.push(page);
  if (page === "transfer") fillForm(lastState);
  afterNav();
}

function navTab(page) {
  navStack = [page];
  afterNav();
}

function navBack() {
  if (navStack.length > 1) navStack.pop();
  afterNav();
}

function goHome() {
  navOverride = true;
  navTab("home");
}

function showToast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), 1800);
}

function maskAccount(no) {
  const s = String(no || "");
  return s ? "•••• " + s.slice(-4) : "—";
}

function payeeInfo(accountId) {
  const app = lastState ? lastState.app : null;
  if (!app || !accountId) return null;
  const d = (app.designated || []).find((p) => p.account_id === accountId);
  if (d) return { kind: "designated", ...d };
  const f = (app.frequent || []).find((p) => p.account_id === accountId);
  if (f) return { kind: "frequent", ...f };
  return null;
}

function updatePayeeHint() {
  const hint = document.getElementById("tf-payee-hint");
  if (!hint) return;
  const to = document.getElementById("f-to").value.trim();
  const info = payeeInfo(to);
  hint.className = "payee-hint";
  if (!to) {
    hint.textContent = "";
  } else if (info && info.kind === "designated") {
    hint.textContent =
      "約定帳戶：" + info.nickname + (info.added_days_ago !== null && info.added_days_ago !== undefined
        ? "（" + info.added_days_ago + " 天前新增）"
        : "");
  } else if (info) {
    hint.textContent = "常用收款人：" + info.nickname;
  } else {
    hint.textContent = "非約定帳戶：第一次轉帳，請再確認一次帳號";
    hint.classList.add("new");
  }
}

function choosePayee(accountId) {
  if (navStack[navStack.length - 2] === "transfer") {
    navStack.pop();
  } else {
    navStack[navStack.length - 1] = "transfer";
    fillForm(lastState);
  }
  document.getElementById("f-to").value = accountId;
  updatePayeeHint();
  afterNav();
}

function txRow(item) {
  const row = document.createElement("div");
  row.className = "tx-row";
  const icon = document.createElement("span");
  icon.className = "tx-icon";
  icon.appendChild(makeIcon("transfer"));
  const main = document.createElement("span");
  main.className = "tx-main";
  const title = document.createElement("strong");
  title.textContent = "轉帳給 " + (item.nickname || item.to_account);
  const sub = document.createElement("span");
  sub.textContent = String(item.sim_time || "").slice(0, 10).replace(/-/g, "/") + (item.purpose ? " ・ " + item.purpose : "");
  main.append(title, sub);
  const amt = document.createElement("span");
  amt.className = "tx-amt";
  amt.textContent = "-" + fmtInt(item.amount);
  row.append(icon, main, amt);
  return row;
}

function fillTxList(id, items) {
  const box = document.getElementById(id);
  box.innerHTML = "";
  if (!items.length) {
    const empty = document.createElement("div");
    empty.className = "tx-empty";
    empty.textContent = "近期沒有交易";
    box.appendChild(empty);
    return;
  }
  items.forEach((it) => box.appendChild(txRow(it)));
  paintIcons(box);
}

function payeeButton(p, tag) {
  const b = document.createElement("button");
  b.className = "menu-item";
  b.appendChild(makeIcon("user"));
  const text = document.createElement("span");
  text.className = "mi-text";
  text.textContent = p.nickname || p.account_id;
  const small = document.createElement("small");
  small.textContent = "999 示範銀行 ・ " + p.account_id + (tag ? " ・ " + tag : "");
  text.appendChild(small);
  b.appendChild(text);
  const chev = makeIcon("chevron");
  chev.classList.add("mi-chev");
  b.appendChild(chev);
  b.addEventListener("click", () => choosePayee(p.account_id));
  return b;
}

function noticeItem(title, body, tone, onClick) {
  const n = document.createElement(onClick ? "button" : "div");
  n.className = "notice" + (tone ? " " + tone : "");
  const t = document.createElement("strong");
  t.textContent = title;
  const s = document.createElement("span");
  s.textContent = body;
  n.append(t, s);
  if (onClick) n.addEventListener("click", onClick);
  return n;
}

function openDelayed() {
  navOverride = false;
  if (lastState) renderPhone(lastState);
}

function renderApp(state) {
  const app = state.app;
  const delay = state.delay && state.delay.status === "延後中" ? state.delay : null;
  const key = JSON.stringify([app, delay, balanceHidden, state.sim_time, state.owner]);
  if (key === lastAppKey) return;
  lastAppKey = key;

  const owner = (app && app.owner) || state.owner || "";
  const hour = state.sim_time ? Number(String(state.sim_time).slice(11, 13)) : 12;
  const hello = hour >= 5 && hour < 11 ? "早安" : hour >= 11 && hour < 18 ? "午安" : "晚安";
  document.getElementById("home-greet").textContent = owner ? hello + "，" + owner : "你好";

  // 後端已經扣掉這次 Demo 中送出的轉帳
  const balance = app ? app.balance : null;
  const balanceText = balance === null ? "—" : balanceHidden ? "NT$ ＊＊＊＊＊" : "NT$ " + fmtInt(balance);
  document.getElementById("home-balance").textContent = balanceText;
  document.getElementById("acc-balance").textContent = balance === null ? "—" : "NT$ " + fmtInt(balance);
  const masked = maskAccount(app && app.account_no);
  document.getElementById("home-account-no").textContent = masked;
  document.getElementById("acc-account-no").textContent = app ? app.account_no : "—";
  document.getElementById("tf-from").textContent = app ? "臺幣活期 " + masked : "—";
  document.getElementById("tf-balance").textContent = balance === null ? "" : "可用餘額 " + fmtInt(balance) + " 元";

  // 最近交易：後端已把這次 Demo 中送出的轉帳排在歷史資料前面
  const recent = app ? app.recent : [];
  fillTxList("home-recent", recent.slice(0, 3));
  fillTxList("acc-tx", recent);

  // 延後中的轉帳：首頁橫幅、通知紅點
  const banner = document.getElementById("home-delay-banner");
  banner.classList.toggle("hidden", !delay);
  if (delay) {
    banner.innerHTML = "";
    banner.appendChild(makeIcon("pause"));
    const txt = document.createElement("span");
    txt.className = "tip-text";
    const s = document.createElement("strong");
    s.textContent = "有一筆轉帳延後中";
    const sub = document.createElement("span");
    sub.textContent = fmtInt(delay.amount) + " 元轉給 " + delay.to_account + "，錢還沒有轉出";
    txt.append(s, sub);
    banner.appendChild(txt);
    const chev = makeIcon("chevron");
    chev.classList.add("mi-chev");
    banner.appendChild(chev);
    paintIcons(banner);
  }
  document.getElementById("home-bell-dot").classList.toggle("hidden", !delay);
  document.getElementById("tab-bell-dot").classList.toggle("hidden", !delay);

  // 收款人選單
  const des = document.getElementById("payee-designated");
  des.innerHTML = "";
  (app ? app.designated : []).forEach((p) => {
    const tag = p.added_days_ago !== null && p.added_days_ago !== undefined && p.added_days_ago <= 7
      ? p.added_days_ago + " 天前新增"
      : "";
    des.appendChild(payeeButton(p, tag));
  });
  if (!des.children.length) des.appendChild(noticeItem("沒有約定帳戶", "", "plain"));
  const freq = document.getElementById("payee-frequent");
  freq.innerHTML = "";
  (app ? app.frequent : []).forEach((p) => freq.appendChild(payeeButton(p, "")));
  if (!freq.children.length) freq.appendChild(noticeItem("還沒有常用收款人", "", "plain"));
  paintIcons(des);
  paintIcons(freq);

  // 通知
  const list = document.getElementById("notice-list");
  list.innerHTML = "";
  if (delay) {
    list.appendChild(
      noticeItem(
        "轉帳延後中",
        fmtInt(delay.amount) + " 元轉給 " + delay.to_account + " 已暫停，" + fmtTime(delay.confirm_time) + " 會再問你一次。點這裡查看。",
        "warn",
        openDelayed
      )
    );
  }
  (app ? app.sent : []).forEach((t) => {
    list.appendChild(noticeItem("轉帳成功", "已轉出 " + fmtInt(t.amount) + " 元給 " + t.to_account + "。", "ok"));
  });
  list.appendChild(noticeItem("防詐提醒", "「先繳保證金才能出金」是假投資常見的說法。", ""));
  list.appendChild(noticeItem("防詐提醒", "銀行不會打電話要你操作 ATM、網銀或提供密碼。", ""));
  list.appendChild(noticeItem("防詐提醒", "網拍、租屋先匯訂金前，先確認對方身分。", ""));

  // 我的
  document.getElementById("me-name").textContent = owner || "—";
  document.getElementById("me-avatar").textContent = owner ? (owner.startsWith("小") ? owner.charAt(1) : owner.charAt(0)) : "—";
}

function renderMediumCard(state) {
  const ul = document.getElementById("medium-reasons");
  ul.innerHTML = "";
  if (state.risk && state.risk.reasons) {
    state.risk.reasons.forEach((r) => {
      const li = document.createElement("li");
      li.textContent = r;
      ul.appendChild(li);
    });
  }
}

function renderConversation(state) {
  const conv = state ? state.conversation : null;
  const log = document.getElementById("chat-log");
  const messages = conv ? conv.messages.slice() : [];
  if (pendingReply !== null) {
    messages.push({ role: "user", text: pendingReply, kind: pendingKind === "paste" ? "paste" : undefined });
  }

  const key = JSON.stringify(messages);
  if (key !== lastChatKey) {
    lastChatKey = key;
    log.innerHTML = "";
    messages.forEach((m) => {
      const b = document.createElement("div");
      let cls = "bubble " + (m.role === "user" ? "user" : "assistant");
      if (m.kind === "paste") cls += " paste";
      if (m.hit_165) cls += " hit";
      b.className = cls;
      b.textContent = m.kind === "paste" ? "【貼上的訊息】" + m.text : m.text;
      log.appendChild(b);
    });
    log.scrollTop = log.scrollHeight;
    chatNeedsScroll = true; // 對話畫面還沒顯示時捲動無效，顯示後再捲一次
  }

  const finished = !!(conv && conv.finished);
  const waiting = pendingReply !== null;
  fillChips("chat-quick", conv && !finished && !waiting ? conv.quick_replies || [] : [], (t) => {
    document.getElementById("chat-input").value = t;
    sendText("reply");
  });
  document.getElementById("chat-typing").classList.toggle("hidden", !waiting);
  document.getElementById("chat-locked").classList.toggle("hidden", !finished);
  const input = document.getElementById("chat-input");
  const send = document.getElementById("chat-send");
  input.disabled = finished || waiting;
  send.disabled = finished || waiting;
  if (finished) input.placeholder = "請從下方按鈕選擇";
  else input.placeholder = "輸入你的回覆";

  // 貼上入口：滿 4 輪或貼上 3 次後停用；對話框與三個大按鈕不受貼上上限影響
  const pasteDisabled = !conv || conv.paste_disabled;
  const limitReached = !!(conv && conv.paste_count >= conv.paste_limit);
  const pasteInput = document.getElementById("paste-input");
  pasteInput.disabled = pasteDisabled || waiting;
  document.getElementById("paste-send").disabled = pasteDisabled || waiting;
  document.getElementById("paste-limit").classList.toggle("hidden", !limitReached);
  pasteInput.placeholder = limitReached ? "已達貼上次數上限" : "貼上對方傳的訊息";
}

function renderDelayed(state) {
  const d = state.delay;
  const conv = state.conversation;
  const guessEl = document.getElementById("delayed-guess");
  if (d) {
    guessEl.textContent = d.delayed_message;
  } else {
    const guess = conv ? textOr(conv.guessed_next_step, "") : "";
    guessEl.textContent = guess
      ? "剛剛猜到的下一步：" + guess + "。如果對方接下來真的這樣要求，就是我們剛剛說的情況。"
      : "先休息一下，不用急著決定。";
  }
  const agent = !!(d && d.agent_confirmed_scam);
  document.getElementById("delayed-agent").classList.toggle("hidden", !agent);
  document.getElementById("delayed-cancel-btn").textContent = agent ? "取消轉帳" : "取消這筆轉帳";
  document.getElementById("delayed-deadline").textContent = d
    ? "24 小時後（" + fmtTime(d.confirm_time) + "）會再問你一次；48 小時內沒有決定就自動取消，絕不會自動送出。"
    : "";

  document.getElementById("delay-yes-title").textContent = d ? d.yes_title : "";
  document.getElementById("delay-yes-body").textContent = d ? d.yes_body : "";

  const ff = document.getElementById("btn-ff");
  ff.disabled = !(d && d.status === "延後中");
}

// ---------------------------------------------------------------------------
// 中風險「幫我確認一下」、重新評估結果、轉接反詐專員
// ---------------------------------------------------------------------------

let recheckPending = null; // 送出後、回應前的答案
let lastRecheckKey = "";
let lastResultKey = "";
let lastHandoffKey = "";
let lastBoHandoffKey = "";
let holdRecheckUntil = 0; // 答完最後一題後，在問答畫面多停一下讓使用者看到總結

function makeBtn(label, cls, onClick) {
  const b = document.createElement(cls === "small-link" ? "a" : "button");
  b.className = cls;
  b.textContent = label;
  b.addEventListener("click", onClick);
  return b;
}

async function decide(action) {
  try {
    await api("/api/conversation/decision", { action: action });
  } finally {
    await refresh();
  }
}

async function requestHandoff() {
  try {
    await api("/api/handoff/request");
  } finally {
    await refresh();
  }
}

function fillBubbles(log, messages) {
  log.innerHTML = "";
  messages.forEach((m) => {
    const b = document.createElement("div");
    let cls = "bubble " + (m.role === "user" ? "user" : "assistant");
    if (m.kind === "paste") cls += " paste";
    if (m.hit_165) cls += " hit";
    if (m.kind === "summary") cls += " summary";
    b.className = cls;
    b.textContent = m.kind === "paste" ? "【貼上的訊息】" + m.text : m.text;
    log.appendChild(b);
  });
  log.scrollTop = log.scrollHeight;
}

function fillChips(boxId, labels, onPick) {
  const box = document.getElementById(boxId);
  const key = JSON.stringify(labels);
  if (box.dataset.key !== key) {
    box.dataset.key = key;
    box.innerHTML = "";
    labels.forEach((t) => box.appendChild(makeBtn(t, "qr-chip", () => onPick(t))));
  }
  box.classList.toggle("hidden", !labels.length);
}

function renderRecheck(state) {
  const rc = state ? state.recheck : null;
  const log = document.getElementById("recheck-log");
  const messages = rc ? rc.messages.slice() : [];
  if (recheckPending !== null) messages.push({ role: "user", text: recheckPending });
  const key = JSON.stringify(messages);
  if (key !== lastRecheckKey) {
    lastRecheckKey = key;
    fillBubbles(log, messages);
  }
  const waiting = recheckPending !== null;
  document.getElementById("recheck-progress").textContent = rc
    ? (rc.finished ? "完成" : "第 " + (rc.answered + 1) + " / " + rc.total + " 題")
    : "";
  document.getElementById("recheck-typing").classList.toggle("hidden", !waiting);
  const options = rc && rc.current && !waiting ? rc.current.options : [];
  fillChips("recheck-quick", options, (t) => sendRecheck(t));
  const off = !rc || rc.finished || waiting;
  document.getElementById("recheck-input").disabled = off;
  document.getElementById("recheck-send").disabled = off;
}

async function sendRecheck(text) {
  const input = document.getElementById("recheck-input");
  const t = (text || "").trim();
  if (!t || recheckPending !== null) return;
  const rc = lastState ? lastState.recheck : null;
  const last = !!(rc && rc.answered + 1 >= rc.total);
  recheckPending = t;
  input.value = "";
  renderRecheck(lastState);
  try {
    await Promise.all([api("/api/recheck/answer", { text: t }), sleep(MIN_TYPING_MS)]);
    if (last) {
      holdRecheckUntil = Date.now() + 1600;
      setTimeout(refresh, 1650);
    }
  } catch (e) {
    input.value = t;
  } finally {
    recheckPending = null;
    await refresh();
  }
}

const RESULT_COPY = {
  LOW: { icon: "✓", cls: "ok", title: "看起來沒有明顯問題" },
  MEDIUM: { icon: "!", cls: "warn", title: "還有一些地方要小心" },
  HIGH: { icon: "!", cls: "stop", title: "風險提高了，先別急著轉" },
};

function renderRecheckResult(state) {
  const rc = state.recheck;
  const risk = state.risk;
  const base = state.base_risk;
  if (!rc || !rc.result || !risk || !base) return;
  const key = JSON.stringify([rc.result, base]);
  if (key === lastResultKey) return;
  lastResultKey = key;

  const level = risk.level;
  const copy = RESULT_COPY[level] || RESULT_COPY.MEDIUM;
  const icon = document.getElementById("rr-icon");
  icon.textContent = copy.icon;
  icon.className = "big-icon " + copy.cls;
  document.getElementById("rr-title").textContent = copy.title;
  document.getElementById("rr-score").innerHTML = "";
  const sc = document.getElementById("rr-score");
  const from = document.createElement("span");
  from.className = "rr-from";
  from.textContent = base.score + " 分";
  const arrow = document.createElement("span");
  arrow.textContent = "→";
  const to = document.createElement("span");
  to.className = "level-badge level-" + level;
  to.textContent = risk.score + " 分 ・ " + (LEVEL_NAMES[level] || level);
  sc.append(from, arrow, to);

  const ul = document.getElementById("rr-reasons");
  ul.innerHTML = "";
  const items = level === "LOW"
    ? (rc.lowered.length ? rc.lowered.map((r) => "你說：" + r) : ["你的回答沒有發現新的疑點。"])
    : rc.result.reasons.slice(0, 4);
  items.forEach((r) => {
    const li = document.createElement("li");
    li.textContent = r;
    ul.appendChild(li);
  });

  const box = document.getElementById("rr-actions");
  box.innerHTML = "";
  if (level === "LOW") {
    box.append(
      makeBtn("確認轉帳", "primary", () => decide("仍要轉帳")),
      makeBtn("取消轉帳", "secondary", () => decide("取消轉帳"))
    );
  } else if (level === "MEDIUM") {
    const pair = document.createElement("div");
    pair.className = "btn-pair";
    pair.append(
      makeBtn("取消轉帳", "secondary", () => decide("取消轉帳")),
      makeBtn("仍要轉帳", "secondary", () => decide("仍要轉帳"))
    );
    box.append(makeBtn("轉接專員確認", "primary", requestHandoff), pair);
  } else {
    box.append(
      makeBtn("取消轉帳", "primary danger", () => decide("取消轉帳")),
      makeBtn("轉接專員確認", "primary", requestHandoff),
      makeBtn("延後 24 小時", "secondary", () => decide("延後24小時")),
      makeBtn("我已確認，仍要轉帳", "small-link", () => decide("我已確認，仍要轉帳"))
    );
  }
}

// -- 擋下：說明為什麼、提醒對方的下一步、通報收款人（沒有任何送出的按鈕）--------------

let lastBlockKey = "";

function fillList(id, items) {
  const ul = document.getElementById(id);
  ul.innerHTML = "";
  items.forEach((t) => ul.appendChild(el("li", "", t)));
}

async function reportPayee(channel) {
  try {
    await api("/api/block/report", { channel });
  } catch (e) { /* api() 已經提示錯誤 */ }
  await refresh();
}

function renderBlocked(state) {
  const b = state.block;
  if (!b) return;
  const key = JSON.stringify(b);
  if (key === lastBlockKey) return;
  lastBlockKey = key;

  document.getElementById("blk-sub").textContent =
    "這筆 " + fmtInt(b.amount) + " 元沒有轉出，還在你的帳戶裡。";
  document.getElementById("blk-why").textContent = b.why;
  const also = document.getElementById("blk-also");
  also.innerHTML = "";
  if (b.other_reasons.length) {
    also.appendChild(el("span", "blk-also-k", "另外"));
    b.other_reasons.forEach((r) => also.appendChild(el("span", "blk-tag", r)));
  }
  fillList("blk-next", b.next_moves);
  document.getElementById("blk-new-acct").textContent = b.new_account_warning;
  document.getElementById("blk-checks-title").textContent = b.checks_title;
  fillList("blk-checks", b.checks);
  document.getElementById("blk-paid").textContent = b.already_paid;

  const done = document.getElementById("blk-done");
  const ask = document.getElementById("blk-report-ask");
  if (b.report) {
    fillChips("blk-channels", [], () => {});
    ask.classList.add("hidden");
    done.textContent = "已收到你的通報（" + b.report.channel + "）。反詐專員會一併審查這個帳戶，謝謝你幫其他人避開。";
    done.classList.remove("hidden");
  } else {
    ask.classList.remove("hidden");
    done.classList.add("hidden");
    fillChips("blk-channels", b.report_channels, reportPayee);
  }
}

const HANDOFF_LINES = ["專員會在 App 內和你通話，這通電話是真的", "專員不會要你轉帳，也不會跟你要密碼或驗證碼"];

function renderHandoff(state) {
  const h = state.handoff;
  if (!h) return;
  const level = state.risk ? state.risk.level : "";
  const sum = h.summary || {};
  const key = JSON.stringify([h.status, level, sum.guessed_next_step]);
  if (key === lastHandoffKey) return;
  lastHandoffKey = key;

  const icon = document.getElementById("ho-icon");
  const title = document.getElementById("ho-title");
  const sub = document.getElementById("ho-sub");
  const lines = document.getElementById("ho-lines");
  const box = document.getElementById("ho-actions");
  lines.innerHTML = "";
  box.innerHTML = "";
  const stillSend = level === "HIGH"
    ? makeBtn("我已確認，仍要轉帳", "small-link", () => decide("我已確認，仍要轉帳"))
    : makeBtn("仍要轉帳", "small-link", () => decide("仍要轉帳"));

  if (h.status === "waiting") {
    icon.textContent = "☎";
    icon.className = "big-icon call ringing";
    title.textContent = "正在為你轉接反詐專員";
    sub.textContent = "預計 1 分鐘內接通。這筆轉帳先保留，不會送出，也不用等 24 小時。";
    HANDOFF_LINES.forEach((t) => {
      const li = document.createElement("li");
      li.textContent = t;
      lines.appendChild(li);
    });
    box.append(
      makeBtn("取消轉帳", "secondary", () => decide("取消轉帳")),
      makeBtn("不用了，回上一步", "small-link", () => decide("返回"))
    );
  } else if (h.status === "scam") {
    icon.textContent = "!";
    icon.className = "big-icon stop";
    title.textContent = "專員確認這很可能是詐騙";
    sub.textContent = sum.guessed_next_step
      ? "專員提醒：" + sum.guessed_next_step + "。先不要匯款給對方。"
      : "專員提醒：先不要匯款給對方。";
    box.append(
      makeBtn("取消轉帳", "primary danger", () => decide("取消轉帳")),
      makeBtn("撥打 165", "secondary", () => decide("撥打165")),
      stillSend
    );
  } else if (h.status === "ok") {
    icon.textContent = "✓";
    icon.className = "big-icon ok";
    title.textContent = "專員確認沒有問題";
    sub.textContent = "專員已經和你確認過收款人與用途。要不要送出，還是由你決定。";
    box.append(
      makeBtn("確認送出", "primary", () => decide("確認送出")),
      makeBtn("取消轉帳", "secondary", () => decide("取消轉帳"))
    );
  } else {
    icon.textContent = "☎";
    icon.className = "big-icon neutral";
    title.textContent = "專員暫時沒有接通";
    sub.textContent = "可以再轉接一次，或先延後 24 小時，這段時間錢不會轉出。";
    box.append(
      makeBtn("再轉接一次", "primary", requestHandoff),
      makeBtn("延後 24 小時", "secondary", () => decide("延後24小時")),
      makeBtn("取消轉帳", "secondary", () => decide("取消轉帳")),
      stillSend
    );
  }
}

function renderBoHandoff(bo) {
  const h = bo.handoff || null;
  const box = document.getElementById("bo-handoff");
  box.classList.toggle("hidden", !h);
  if (!h) {
    lastBoHandoffKey = "";
    return;
  }
  const key = JSON.stringify(h);
  if (key === lastBoHandoffKey) return;
  lastBoHandoffKey = key;

  const status = document.getElementById("bo-ho-status");
  status.textContent = h.status_label;
  status.className = "ho-status ho-" + h.status;

  const sum = h.summary || {};
  const rows = [
    ["風險", sum.level ? sum.level + " " + (sum.level_label || "") + "（" + sum.score + " 分）" : "—"],
    ["對話判斷", sum.scam_type && sum.scam_type !== "不確定" ? sum.scam_type : "—"],
    ["猜測的下一步", sum.guessed_next_step || "—"],
    ["165 命中", sum.hits_165 && sum.hits_165.length ? sum.hits_165.join("、") : "無"],
  ];
  (sum.recheck_answers || []).forEach((a, i) => rows.push(["確認問答 " + (i + 1), a]));
  (sum.reasons || [])
    .filter((r) => !r.startsWith("你說："))
    .slice(0, 3)
    .forEach((r, i) => rows.push(["理由 " + (i + 1), r]));
  const summary = document.getElementById("bo-ho-summary");
  summary.innerHTML = "";
  rows.forEach(([k, v]) => {
    const row = document.createElement("div");
    row.className = "bo-row";
    const kk = document.createElement("span");
    kk.className = "bo-k";
    kk.textContent = k;
    const vv = document.createElement("span");
    vv.className = "bo-v";
    vv.textContent = v;
    row.append(kk, vv);
    summary.appendChild(row);
  });

  const actions = document.getElementById("bo-ho-actions");
  actions.innerHTML = "";
  if (h.status === "waiting") {
    const cls = { "確認是詐騙": "primary danger", "確認沒有問題": "secondary", "未接通": "secondary" };
    (h.results || []).forEach((r) => {
      actions.appendChild(
        makeBtn(r, cls[r] || "secondary", async () => {
          try {
            await api("/api/handoff/result", { result: r });
          } finally {
            await refresh();
          }
        })
      );
    });
  } else {
    const done = document.createElement("div");
    done.className = "bo-note";
    done.textContent = "已回報：" + h.status_label + "。";
    actions.appendChild(done);
  }
}

function renderRescore(bo) {
  const el = document.getElementById("bo-rescore");
  const base = bo.base_risk;
  const risk = bo.risk;
  el.classList.toggle("hidden", !(base && risk));
  if (base && risk) {
    el.textContent =
      "重新評估：原本 " + base.score + " 分 " + base.level + " → " + risk.score + " 分 " + risk.level + "（依使用者在「幫我確認一下」的回答）";
  }
}

// 控制列與後台面板預設收起，只留手機在中央；按頁首的切換鈕展開
const PANELS = { control: "control-bar", backoffice: "back-office" };

function setPanel(name, open) {
  document.getElementById(PANELS[name]).classList.toggle("is-collapsed", !open);
  // 後台收起時，控制列浮在手機左邊，手機維持在正中央
  if (name === "backoffice") document.querySelector(".layout").classList.toggle("bo-open", open);
  document.querySelectorAll('.hdr-toggle[data-panel-toggle="' + name + '"]').forEach((b) => {
    b.classList.toggle("on", open);
    b.setAttribute("aria-pressed", String(open));
  });
}

function togglePanel(name) {
  setPanel(name, document.getElementById(PANELS[name]).classList.contains("is-collapsed"));
}

// Demo 控制列：對話輔助只在一分鐘對話時出現，快轉只在有延後中的轉帳時出現
function renderControlCards(state) {
  const inConv = state.screen === "conversation";
  const delayOpen = !!(state.delay && state.delay.status === "延後中");
  const handoffWaiting = !!(state.handoff && state.handoff.status === "waiting");
  document.getElementById("cb-handoff").classList.toggle("hidden", !handoffWaiting);
  document
    .querySelector('.hdr-toggle[data-panel-toggle="backoffice"]')
    .classList.toggle("has-action", handoffWaiting);
  // 控制列收起時，頁首的切換鈕亮一個小點，提醒現在有建議回覆或快轉可以用
  document
    .querySelector('.hdr-toggle[data-panel-toggle="control"]')
    .classList.toggle("has-action", inConv || delayOpen);
  document.getElementById("cb-conv").classList.toggle("hidden", !inConv);
  document.getElementById("cb-delay").classList.toggle("hidden", !delayOpen);
  document.getElementById("cb-idle").classList.toggle("hidden", inConv || delayOpen || handoffWaiting);
  const chatOff = document.getElementById("chat-input").disabled;
  document.querySelectorAll(".sug-btn[data-suggest]").forEach((b) => { b.disabled = chatOff; });
  const pasteOff = document.getElementById("paste-input").disabled;
  document.querySelectorAll(".paste-sug-btn").forEach((b) => { b.disabled = pasteOff; });
}

function render(state) {
  lastState = state;
  document.getElementById("cur-user").textContent = state.owner || "—";
  document.getElementById("cur-time").textContent = state.sim_time
    ? state.sim_time.replace("T", " ").slice(0, 16)
    : "—";
  // 手機狀態列顯示模擬時間的時:分
  document.getElementById("phone-clock").textContent = state.sim_time
    ? String(state.sim_time).slice(11, 16)
    : "--:--";
  document.getElementById("call-toggle").checked = !!state.call_on;
  document.querySelectorAll(".scn-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.scenario === state.scenario_id);
  });
  document.getElementById("llm-backend").textContent = (state.llm_backend || "—").replace(/^LLM：/, "");

  renderForm(state);
  renderMediumCard(state);
  renderBackOffice(state);
  renderConversation(state);
  renderRecheck(state);
  renderRecheckResult(state);
  renderHandoff(state);
  renderBlocked(state);
  renderDelayed(state);
  renderApp(state);
  renderPhone(state);
  renderControlCards(state);
  if (chatNeedsScroll && state.screen === "conversation") {
    const log = document.getElementById("chat-log");
    log.scrollTop = log.scrollHeight;
    chatNeedsScroll = false;
  }

  const sub = document.getElementById("success-sub");
  if (state.transfer) {
    const amount = Number(state.transfer.amount).toLocaleString("zh-TW");
    sub.textContent = "已轉出 " + amount + " 元。";
    const confirmText =
      "將轉出 " + amount + " 元到 " + state.transfer.to_account + "。這是你的決定，我們尊重你。";
    document.getElementById("reconfirm-sub").textContent = confirmText;
    document.getElementById("delay-reconfirm-sub").textContent = confirmText;
  }
}

async function refresh() {
  const state = await getState();
  render(state);
}

async function sendText(kind) {
  const inputId = kind === "paste" ? "paste-input" : "chat-input";
  const path = kind === "paste" ? "/api/conversation/paste" : "/api/conversation/reply";
  const input = document.getElementById(inputId);
  const text = input.value.trim();
  if (!text || pendingReply !== null) return;
  const conv = lastState ? lastState.conversation : null;
  if (kind === "reply" && conv && conv.finished) return;
  if (kind === "paste" && conv && conv.paste_disabled) return;

  pendingReply = text;
  pendingKind = kind;
  input.value = "";
  renderConversation(lastState);
  try {
    await Promise.all([api(path, { text: text }), sleep(MIN_TYPING_MS)]);
  } catch (e) {
    input.value = text; // 送出失敗時把文字放回輸入框
  } finally {
    pendingReply = null;
    pendingKind = null;
    await refresh();
  }
}

function bindEnter(inputId, kind) {
  document.getElementById(inputId).addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) {
      e.preventDefault();
      sendText(kind);
    }
  });
}

function bind() {
  document.querySelectorAll(".scn-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      // 換情境：手機回到 App 首頁（從首頁點「轉帳」進入已帶好資料的表單）
      navOverride = false;
      navStack = ["home"];
      lastFormKey = "";
      document.getElementById("paste-entry").classList.add("collapsed");
      await api("/api/scenario/" + btn.dataset.scenario);
      document.getElementById("phone-screen").scrollTop = 0;
      await refresh();
    });
  });

  // 行動銀行 App：頁面切換
  document.querySelectorAll("[data-nav]").forEach((el) => {
    el.addEventListener("click", () => navTo(el.dataset.nav));
  });
  document.querySelectorAll("[data-tab-nav]").forEach((el) => {
    el.addEventListener("click", () => navTab(el.dataset.tabNav));
  });
  document.querySelectorAll("[data-back]").forEach((el) => {
    el.addEventListener("click", navBack);
  });
  document.querySelectorAll("[data-nav-home]").forEach((el) => {
    el.addEventListener("click", goHome);
  });
  document.querySelectorAll("[data-toast]").forEach((el) => {
    el.addEventListener("click", () => showToast("示範版尚未開放這項功能"));
  });
  document.getElementById("home-delay-banner").addEventListener("click", openDelayed);
  document.getElementById("toggle-balance").addEventListener("click", () => {
    balanceHidden = !balanceHidden;
    if (lastState) renderApp(lastState);
  });
  document.getElementById("f-to").addEventListener("input", updatePayeeHint);

  document.getElementById("call-toggle").addEventListener("change", async (e) => {
    await api("/api/demo/call-toggle", { call_on: e.target.checked });
    await refresh();
  });

  document.getElementById("btn-confirm").addEventListener("click", async () => {
    const body = {
      to_account: document.getElementById("f-to").value,
      amount: parseInt(document.getElementById("f-amount").value, 10),
      purpose: document.getElementById("f-purpose").value,
    };
    try {
      await api("/api/transfer/confirm", body);
    } catch (e) {
      return; // 送出失敗（例如沒填金額）：留在轉帳表單
    }
    navOverride = false; // 交給守門員：接下來顯示評分後的畫面
    await refresh();
  });

  document.querySelectorAll("[data-action]").forEach((el) => {
    el.addEventListener("click", async () => {
      await api("/api/conversation/decision", { action: el.dataset.action });
      await refresh();
    });
  });

  // 24 小時後確認畫面：有／沒有與後續選擇
  document.querySelectorAll("[data-delay]").forEach((el) => {
    el.addEventListener("click", async () => {
      await api("/api/delay/answer", { answer: el.dataset.delay });
      await refresh();
    });
  });

  // 延後中畫面：取消這筆轉帳
  document.querySelectorAll("[data-delay-cancel]").forEach((el) => {
    el.addEventListener("click", async () => {
      await api("/api/delay/cancel");
      await refresh();
    });
  });

  // Demo 控制列：快轉 24 小時
  document.getElementById("btn-ff").addEventListener("click", async () => {
    await api("/api/delay/fast-forward");
    await refresh();
  });

  // 建議回覆：只填入對話框，按送出才送（需求 6.12、6.13）
  document.querySelectorAll(".sug-btn[data-suggest]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = document.getElementById("chat-input");
      if (input.disabled) return;
      input.value = btn.dataset.suggest;
      input.focus();
    });
  });

  // 「老師」訊息：只填入貼上框，按送出才送（任務 12.9）
  document.getElementById("paste-toggle").addEventListener("click", () => {
    document.getElementById("paste-entry").classList.remove("collapsed");
    document.getElementById("paste-input").focus();
  });
  document.querySelectorAll(".paste-sug-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById("paste-entry").classList.remove("collapsed");
      const input = document.getElementById("paste-input");
      if (input.disabled) return;
      input.value = btn.dataset.paste;
      input.focus();
    });
  });

  // 中風險：幫我確認一下；高風險：轉接專員
  document.querySelectorAll("[data-recheck-start]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api("/api/recheck/start");
      } finally {
        await refresh();
      }
    });
  });
  document.querySelectorAll("[data-handoff]").forEach((btn) => btn.addEventListener("click", requestHandoff));
  document.getElementById("recheck-send").addEventListener("click", () =>
    sendRecheck(document.getElementById("recheck-input").value)
  );
  document.getElementById("recheck-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) {
      e.preventDefault();
      sendRecheck(e.target.value);
    }
  });
  document.getElementById("cb-open-bo").addEventListener("click", () => setPanel("backoffice", true));

  // 頁首切換鈕與面板右上角的「收起」
  document.querySelectorAll("[data-panel-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => togglePanel(btn.dataset.panelToggle));
  });

  // 後台分頁
  document.querySelectorAll(".bo-tab").forEach((tab) => {
    tab.addEventListener("click", () => selectTab(tab.dataset.tab));
  });

  // 營運 KPI：重設統計（只清 KPI，不影響目前的轉帳）
  document.getElementById("kpi-reset").addEventListener("click", async () => {
    await api("/api/backoffice/kpi/reset");
    await refresh();
  });

  document.getElementById("chat-send").addEventListener("click", () => sendText("reply"));
  document.getElementById("paste-send").addEventListener("click", () => sendText("paste"));
  bindEnter("chat-input", "reply");
  bindEnter("paste-input", "paste");
}

paintIcons();
bind();
// 網址加上 #kpi 或 #mule 時，後台直接打開該分頁（簡報時可以先開好）
if (location.hash === "#kpi" || location.hash === "#mule") {
  selectTab(location.hash.slice(1));
  setPanel("backoffice", true);
}
// 網址加上 #page=payees 之類時，手機直接打開該頁（例如 #page=guard 打開守門員說明）
const pageMatch = location.hash.match(/^#page=(\w+)$/);
if (pageMatch && APP_PAGES[pageMatch[1]]) {
  navStack = TAB_PAGES.includes(pageMatch[1]) ? [pageMatch[1]] : ["home", pageMatch[1]];
}
refresh();
setInterval(refresh, 1000);
