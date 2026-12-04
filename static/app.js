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
  "handoff",
];

// 版面：index.html 開頭的小程式依網址設定 data-view（desktop／phone／backoffice）
const VIEW = document.documentElement.getAttribute("data-view") || "desktop";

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

// 上一次套用到輸入框的伺服器表單內容。只有伺服器的表單內容改變時（例如按情境按鈕）
// 才覆寫輸入框；每秒輪詢若內容沒變，就保留使用者正在輸入的文字。
let appliedFormKey = null;

// 金額加上千分位（例如 150000 → 150,000）
function fmtAmount(value) {
  const n = Number(value);
  if (!isFinite(n)) return "";
  return n.toLocaleString("zh-TW");
}

// 從輸入框取出金額：去掉千分位與其他非數字字元
function parseAmount(text) {
  const digits = String(text || "").replace(/[^\d]/g, "");
  return digits ? parseInt(digits, 10) : NaN;
}

function renderForm(state) {
  document.getElementById("from-owner").textContent = state.owner || "請先在 Demo 控制選擇情境";
  if (state.screen !== "transfer_form") return;
  const form = state.form || {};
  const key = JSON.stringify([form.to_account || "", form.amount || "", form.purpose || ""]);
  if (key === appliedFormKey) return;
  appliedFormKey = key;
  document.getElementById("f-to").value = form.to_account || "";
  document.getElementById("f-amount").value = form.amount ? fmtAmount(form.amount) : "";
  document.getElementById("f-purpose").value = form.purpose || "";
}

// 空狀態文字（後台各卡片沒有資料時）
function setEmpty(box, text) {
  box.innerHTML = "";
  const div = document.createElement("div");
  div.className = "empty";
  div.textContent = text;
  box.appendChild(div);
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
function renderTurns(rows, entered) {
  const box = document.getElementById("bo-turns");
  box.innerHTML = "";
  if (!rows || !rows.length) {
    setEmpty(box, entered ? "使用者還沒有回覆" : "尚未進入一分鐘對話");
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
    li.className = "empty";
    li.textContent = risk ? "沒有命中任何規則" : "尚未評分（按下「確認轉帳」後顯示）";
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
    setEmpty(box, "按下「確認轉帳」後顯示");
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
    setEmpty(box, "尚無關懷電話紀錄");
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
  const key = JSON.stringify(hits) + (state.conversation ? "|conv" : "");
  if (key === last165Key) return;
  last165Key = key;
  const box = document.getElementById("bo-165");
  box.innerHTML = "";
  if (!hits.length) {
    setEmpty(box, state.conversation ? "尚無 165 命中（使用者貼上訊息後才會比對）" : "尚無 165 命中");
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
    setEmpty(box, "目前沒有延後中的轉帳");
    return;
  }
  list.forEach((d) => {
    const card = document.createElement("div");
    card.className = "bo-delay-card" + (d.handoff_requested ? " handoff" : "");

    const head = document.createElement("div");
    head.className = "bo-turn-head";
    const headText = document.createElement("span");
    headText.textContent = d.to_account + " ・ " + fmtAmount(d.amount) + " 元";
    head.appendChild(headText);
    if (d.handoff_requested) {
      const tag = document.createElement("span");
      tag.className = "tag-handoff";
      tag.textContent = d.handoff_label || "使用者要求真人專員";
      head.appendChild(tag);
    }
    card.appendChild(head);

    // 轉接真人專員（需求 25）：附上 AI 已整理的詐騙類型、階段與猜測的下一步
    if (d.handoff) {
      const hb = document.createElement("div");
      hb.className = "handoff-box";
      const ht = document.createElement("div");
      ht.className = "handoff-box-title";
      ht.textContent = "AI 已整理給專員";
      hb.appendChild(ht);
      [
        ["詐騙類型", textOr(d.handoff.scam_type, "不確定")],
        ["階段", textOr(d.handoff.stage, "無")],
        ["猜測的下一步", textOr(d.handoff.guessed_next_step, "無")],
      ].forEach(([label, value]) => {
        const line = document.createElement("div");
        line.className = "bo-turn-line";
        line.textContent = label + "：" + value;
        hb.appendChild(line);
      });
      if (d.handoff.pending) {
        const wait = document.createElement("div");
        wait.className = "handoff-wait";
        wait.textContent = "使用者正在等待專員，請按「撥打關懷電話」接手";
        hb.appendChild(wait);
      }
      card.appendChild(hb);
    }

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

function renderBackOffice(state) {
  const bo = state.back_office || {};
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

  if (risk && !risk.reasons.length) {
    const li = document.createElement("li");
    li.className = "empty";
    li.textContent = "沒有任何理由（低風險直接放行）";
    reasonsEl.appendChild(li);
  } else if (!risk) {
    const li = document.createElement("li");
    li.className = "empty";
    li.textContent = "尚未評分";
    reasonsEl.appendChild(li);
  }

  const final = bo.final_decision || {};
  document.getElementById("bo-final").textContent = textOr(final.choice_label, "—");
  const statusEl = document.getElementById("bo-status");
  const statusText = textOr(final.status_label, "—");
  statusEl.textContent = statusText;
  statusEl.setAttribute("data-status", statusText);

  const an = bo.analysis || {};
  document.getElementById("bo-rounds").textContent = an.entered ? an.rounds + " / " + an.max_rounds : "未進入對話";
  document.getElementById("bo-scam-type").textContent = an.entered ? textOr(an.current_scam_type, "—") : "—";
  document.getElementById("bo-stage").textContent = an.entered ? textOr(an.current_stage, "—") : "—";
  document.getElementById("bo-guess").textContent = an.entered ? textOr(an.guessed_next_step, "無") : "—";
  renderTurns(an.turns || [], !!an.entered);
  render165(state);
  renderDelayedList(state);
  renderCareLog(bo.care_calls || []);
  renderSecondOpinion(bo.second_opinion || null);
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
      const isUser = m.role === "user";
      const row = document.createElement("div");
      row.className = "msg-row " + (isUser ? "from-user" : "from-ai");
      if (!isUser) {
        const avatar = document.createElement("div");
        avatar.className = "avatar";
        avatar.textContent = "AI";
        row.appendChild(avatar);
      }
      const col = document.createElement("div");
      col.className = "msg-col";
      const label = document.createElement("div");
      label.className = "msg-label";
      label.textContent = isUser ? (m.kind === "paste" ? "你貼上的訊息" : "你") : "示範銀行 防詐小幫手";
      col.appendChild(label);
      const b = document.createElement("div");
      let cls = "bubble " + (isUser ? "user" : "assistant");
      if (m.kind === "paste") cls += " paste";
      if (m.hit_165) cls += " hit";
      b.className = cls;
      b.textContent = m.text;
      col.appendChild(b);
      row.appendChild(col);
      log.appendChild(row);
    });
    log.scrollTop = log.scrollHeight;
  }

  const finished = !!(conv && conv.finished);
  const waiting = pendingReply !== null;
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

function render(state) {
  lastState = state;
  document.getElementById("cur-user").textContent = state.owner || "—";
  document.getElementById("cur-time").textContent = state.sim_time
    ? state.sim_time.replace("T", " ")
    : "—";
  // 手機頂部列顯示模擬時間的 月/日 時:分
  document.getElementById("phone-clock").textContent = state.sim_time
    ? String(state.sim_time).slice(5, 10).replace("-", "/") + " " + String(state.sim_time).slice(11, 16)
    : "--:--";
  document.getElementById("call-toggle").checked = !!state.call_on;
  document.getElementById("llm-backend").textContent = state.llm_backend || "—";
  document.querySelectorAll(".scn-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.scenario === state.scenario_id);
  });

  renderForm(state);
  renderMediumCard(state);
  renderBackOffice(state);
  renderConversation(state);
  renderDelayed(state);
  showScreen(state.screen);

  const sub = document.getElementById("success-sub");
  if (state.transfer) {
    const amount = fmtAmount(state.transfer.amount);
    sub.textContent = "已轉出 " + amount + " 元到 " + state.transfer.to_account + "。";
    document.getElementById("success-amount").textContent = "NT$ " + amount;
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

// /phone 的「Demo 控制」抽屜
function setDrawer(open) {
  const bar = document.getElementById("control-bar");
  bar.classList.toggle("open", open);
  document.getElementById("drawer-toggle").setAttribute("aria-expanded", open ? "true" : "false");
}

function closeDrawerOnPhone() {
  if (VIEW === "phone") setDrawer(false);
}

function bind() {
  document.getElementById("drawer-toggle").addEventListener("click", () => {
    setDrawer(!document.getElementById("control-bar").classList.contains("open"));
  });

  document.querySelectorAll(".scn-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api("/api/scenario/" + btn.dataset.scenario);
      appliedFormKey = null; // 重按同一個情境也要把表單重新帶入
      closeDrawerOnPhone();
      await refresh();
    });
  });

  // 金額輸入框：輸入時自動加上千分位
  const amountInput = document.getElementById("f-amount");
  amountInput.addEventListener("input", () => {
    const n = parseAmount(amountInput.value);
    amountInput.value = isNaN(n) ? "" : fmtAmount(n);
  });

  document.getElementById("call-toggle").addEventListener("change", async (e) => {
    await api("/api/demo/call-toggle", { call_on: e.target.checked });
    await refresh();
  });

  document.getElementById("btn-confirm").addEventListener("click", async () => {
    const body = {
      to_account: document.getElementById("f-to").value,
      amount: parseAmount(document.getElementById("f-amount").value),
      purpose: document.getElementById("f-purpose").value,
    };
    await api("/api/transfer/confirm", body);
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
    closeDrawerOnPhone();
    await refresh();
  });

  // 建議回覆：只填入對話框，按送出才送（需求 6.12、6.13）
  document.querySelectorAll(".sug-btn[data-suggest]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = document.getElementById("chat-input");
      if (input.disabled) return;
      input.value = btn.dataset.suggest;
      closeDrawerOnPhone();
      input.focus();
    });
  });

  // 「老師」訊息：只填入貼上框，按送出才送（任務 12.9）
  document.querySelectorAll(".paste-sug-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = document.getElementById("paste-input");
      if (input.disabled) return;
      document.getElementById("paste-entry").open = true; // 展開「貼上對方傳的訊息」
      input.value = btn.dataset.paste;
      closeDrawerOnPhone();
      input.focus();
    });
  });

  document.getElementById("chat-send").addEventListener("click", () => sendText("reply"));
  document.getElementById("paste-send").addEventListener("click", () => sendText("paste"));
  bindEnter("chat-input", "reply");
  bindEnter("paste-input", "paste");
}

bind();
refresh();
setInterval(refresh, 1000);
