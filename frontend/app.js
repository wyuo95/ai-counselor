// 마음기록 화면 로직 — 상담 / 감정 대시보드 / 기억 관리
const $ = (sel) => document.querySelector(sel);
const IDLE_LIMIT_MS = 10 * 60 * 1000; // 10분 동안 입력이 없으면 상담 자동 종료

const SERIES = [
  { key: "negativity", label: "부정(전체)", color: "var(--s-negativity)", on: true },
  { key: "sadness", label: "슬픔", color: "var(--s-sadness)", on: true },
  { key: "anger", label: "분노", color: "var(--s-anger)", on: true },
  { key: "anxiety", label: "불안", color: "var(--s-anxiety)", on: true },
  { key: "joy", label: "기쁨", color: "var(--s-joy)", on: false },
];
const LABEL = Object.fromEntries(SERIES.map((s) => [s.key, s.label]));

const state = { sessionId: null, status: null, busy: false, idleTimer: null, user: null };
const TOKEN_KEY = "authToken";

// ── 공통 ──────────────────────────────────────────────
// 모든 요청에 "로그인 표(토큰)"를 실어 보낸다. 서버가 표를 보고 누구의 요청인지 안다.
async function api(path, options = {}) {
  const token = localStorage.getItem(TOKEN_KEY);
  const headers = { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) };
  const res = await fetch(path, { ...options, headers });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && !path.startsWith("/api/auth/")) {
    showLoggedOut("로그인이 필요해요. 로그인해 주세요.");
    throw Object.assign(new Error("로그인이 필요해요."), { needLogin: true });
  }
  if (!res.ok) throw new Error(data.detail || `서버 오류 (${res.status})`);
  return data;
}

// 오류 팝업. 로그인이 필요해서 난 오류는 로그인 화면이 이미 안내하므로 팝업을 또 띄우지 않는다
function warn(message, e) {
  if (e && e.needLogin) return;
  alert(e ? `${message}: ${e.message}` : message);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function fmtTime(iso) {
  if (!iso) return "-";
  return iso.replace("T", " ").slice(0, 16);
}

// ── 탭 전환 ────────────────────────────────────────────
document.querySelectorAll(".tab").forEach((btn) =>
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b === btn));
    document.querySelectorAll(".tab-panel").forEach((p) =>
      p.classList.toggle("active", p.id === `tab-${btn.dataset.tab}`)
    );
    const fail = (e) => warn("화면을 불러오지 못했어요", e);
    if (btn.dataset.tab === "dashboard") loadDashboard().catch(fail);
    if (btn.dataset.tab === "admin") loadAdmin().catch(fail);
  })
);

// ── 초기화 ────────────────────────────────────────────
async function init() {
  try {
    const status = await api("/api/status");
    state.status = status;
    const chip = $("#modeChip");
    chip.textContent = status.demo_mode ? "데모 모드 (API 키 없음)" : `AI 연결됨 · ${status.model}`;
    chip.className = `chip ${status.demo_mode ? "demo" : "ai"}`;
    $("#disclaimer").textContent = "※ " + status.disclaimer;
    const p = status.token_policy;
    $("#policyHint").textContent =
      `AI에게 보내는 내용: 최근 ${p.recent_turns}턴 + 이번 상담 요약 1개 + 관련 기억 상위 ${p.top_k_memories}개 (요약은 ${p.summary_refresh_every}턴마다 갱신)`;
  } catch (e) {
    $("#modeChip").textContent = "서버 연결 실패";
  }
  if (!localStorage.getItem(TOKEN_KEY)) return showAuth();
  try {
    const { user } = await api("/api/auth/me");
    await enterApp(user);
  } catch {
    showAuth();
  }
}

// ── 로그인 / 회원가입 ──────────────────────────────────
let authMode = "login";

function showAuth(message = "") {
  $("#authOverlay").hidden = false;
  setAuthMode(authMode);
  $("#authError").textContent = message; // setAuthMode가 지우므로 그 뒤에 적는다
  $("#authUser").focus();
}

function setAuthMode(mode) {
  authMode = mode;
  const reg = mode === "register";
  $("#authTabLogin").classList.toggle("active", !reg);
  $("#authTabRegister").classList.toggle("active", reg);
  $("#authPass2Row").hidden = !reg;
  $("#authSubmit").textContent = reg ? "회원가입" : "로그인";
  $("#authPassHint").textContent = reg ? "(8자 이상)" : "";
  $("#authPass").autocomplete = reg ? "new-password" : "current-password";
  $("#authError").textContent = "";
}

async function enterApp(user) {
  state.user = user;
  $("#authOverlay").hidden = true;
  $("#userChip").textContent = `${user.username} 님`;
  $("#userChip").hidden = false;
  $("#logoutBtn").hidden = false;
  document.dispatchEvent(new CustomEvent("app:login"));
  // 새로고침해도 진행 중인 상담을 이어간다
  const saved = Number(localStorage.getItem("sessionId"));
  if (saved) await resumeSession(saved);
}

// 로그아웃(또는 만료) 후 화면에 남은 이전 사용자의 내용을 모두 비운다
function showLoggedOut(message = "") {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem("sessionId");
  clearTimeout(state.idleTimer);
  cancelVoice();
  $("#voiceMode").checked = voice.mode = false;
  state.sessionId = null;
  state.user = null;
  state.busy = false;
  $("#userChip").hidden = true;
  $("#logoutBtn").hidden = true;
  $("#messages").innerHTML = "";
  $("#sessionLabel").textContent = "상담을 시작해 주세요";
  $("#memoryList").innerHTML = '<li class="empty">상담을 시작하면 표시돼요</li>';
  $("#emotionBars").innerHTML = '<p class="empty">메시지를 보내면 표시돼요</p>';
  $("#logBox").textContent = "아직 로그가 없어요";
  ["memoryCards", "sessionTable", "statCards", "chart", "emotionTable", "legend", "transcript"].forEach((id) => {
    $("#" + id).innerHTML = "";
  });
  $("#transcriptPanel").hidden = true;
  $("#memorySearch").value = "";
  memoryQuery = "";
  $("#memoryCount").textContent = "";
  setSessionUI(false);
  setPersona("default");
  document.querySelector('[data-tab="chat"]').click();
  document.dispatchEvent(new CustomEvent("app:logout"));
  showAuth(message);
}

$("#authTabLogin").addEventListener("click", () => setAuthMode("login"));
$("#authTabRegister").addEventListener("click", () => setAuthMode("register"));
$("#authForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const username = $("#authUser").value.trim();
  const password = $("#authPass").value;
  const err = $("#authError");
  err.textContent = "";
  if (authMode === "register" && password !== $("#authPass2").value) {
    err.textContent = "비밀번호 확인이 서로 달라요.";
    return;
  }
  $("#authSubmit").disabled = true;
  try {
    const data = await api(`/api/auth/${authMode}`, { method: "POST", body: JSON.stringify({ username, password }) });
    localStorage.setItem(TOKEN_KEY, data.token);
    localStorage.removeItem("sessionId");
    $("#authPass").value = "";
    $("#authPass2").value = "";
    await enterApp(data.user);
  } catch (ex) {
    err.textContent = ex.message;
  } finally {
    $("#authSubmit").disabled = false;
  }
});

$("#logoutBtn").addEventListener("click", async () => {
  try {
    await api("/api/auth/logout", { method: "POST" });
  } catch { /* 이미 만료됐어도 괜찮다 */ }
  showLoggedOut();
});

// 로그인 표가 필요한 파일 내려받기 (주소창으로 열면 표를 못 실어 보내므로 fetch로 받는다)
$("#exportBtn").addEventListener("click", async () => {
  try {
    const data = await api("/api/export");
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: "memory_export.json" });
    a.click();
    URL.revokeObjectURL(url);
  } catch (ex) {
    warn("내보내지 못했어요", ex);
  }
});

// ── 상담 ──────────────────────────────────────────────
function addMessage(role, text, extra = {}) {
  const box = $("#messages");
  const node = el("div", `msg ${role}`);
  node.textContent = text;
  if (extra.persona === "empathetic") node.classList.add("empathetic");
  if (extra.crisis) node.classList.add("crisis");
  if (extra.meta) node.appendChild(el("div", "msg-meta", extra.meta));
  box.appendChild(node);
  box.scrollTop = box.scrollHeight;
  return node;
}

function setSessionUI(active) {
  $("#input").disabled = !active;
  $("#sendBtn").disabled = !active;
  $("#endBtn").disabled = !active;
  $("#micBtn").disabled = !active || !SpeechRec;
  if (!active) cancelVoice();
  $("#startBtn").textContent = active ? "새 상담으로 바꾸기" : "새 상담 시작";
  if (active) $("#input").focus();
}

function setPersona(persona) {
  const chip = $("#personaChip");
  chip.textContent = `persona=${persona}`;
  chip.classList.toggle("empathetic", persona === "empathetic");
}

// 기억의 감정 흐름 / 이어서 물어볼 질문을 덧붙인다
function appendMemoryDetails(parent, m) {
  const trend = m.emotion_trend && m.emotion_trend.text;
  if (trend) parent.appendChild(el("div", "mem-line emo", `💭 감정 흐름: ${trend}`));
  if (m.follow_up) parent.appendChild(el("div", "mem-line follow", `↪ 다음에 물어볼 것: ${m.follow_up}`));
}

function renderMemoryList(memories) {
  const list = $("#memoryList");
  list.innerHTML = "";
  if (!memories.length) {
    list.appendChild(el("li", "empty", "아직 저장된 기억이 없어요 (첫 상담)"));
    return;
  }
  memories.forEach((m) => {
    const li = el("li");
    li.appendChild(el("div", "date", `${m.date} · 점수 ${m.score}`));
    li.appendChild(el("div", "", m.summary));
    appendMemoryDetails(li, m);
    const tags = el("div", "tags");
    m.key_topics.forEach((t) => tags.appendChild(el("span", "tag", t)));
    li.appendChild(tags);
    list.appendChild(li);
  });
}

function renderEmotionBars(emotion) {
  const box = $("#emotionBars");
  box.innerHTML = "";
  SERIES.forEach((s) => {
    const row = el("div", "ebar");
    row.appendChild(el("span", "", s.label));
    const track = el("div", "track");
    const fill = el("div", "fill");
    fill.style.width = `${Math.round(emotion[s.key] * 100)}%`;
    fill.style.background = s.color;
    track.appendChild(fill);
    row.appendChild(track);
    row.appendChild(el("span", "val", emotion[s.key].toFixed(2)));
    box.appendChild(row);
  });
  box.appendChild(el("p", "hint", "세로선 = 공감 모드 기준(0.7)"));
}

function showTyping(on) {
  const existing = $("#typing");
  if (existing) existing.remove();
  if (on) {
    const t = el("div", "typing");
    t.id = "typing";
    t.innerHTML = "상담사가 답을 쓰고 있어요<span>.</span><span>.</span><span>.</span>";
    $("#messages").appendChild(t);
    $("#messages").scrollTop = $("#messages").scrollHeight;
  }
}

function resetIdleTimer() {
  clearTimeout(state.idleTimer);
  if (!state.sessionId) return;
  state.idleTimer = setTimeout(() => {
    addMessage("system", "10분 동안 대화가 없어 상담을 자동으로 종료할게요.");
    endSession();
  }, IDLE_LIMIT_MS);
}

async function startSession() {
  if (state.busy) return;
  state.busy = true;
  $("#startBtn").disabled = true;
  $("#messages").innerHTML = "";
  addMessage("system", "상담을 준비하고 있어요. 지난 기억을 불러오는 중…");
  try {
    const data = await api("/api/sessions/start", { method: "POST", body: "{}" });
    state.sessionId = data.session_id;
    localStorage.setItem("sessionId", data.session_id);
    $("#messages").innerHTML = "";
    addMessage("system", `상담 #${data.session_id} 시작 · ${new Date().toLocaleString("ko-KR")}`);
    addMessage("assistant", data.greeting);
    speakReply(data.greeting);
    $("#sessionLabel").textContent = `상담 #${data.session_id} 진행 중`;
    renderMemoryList(data.memories_used);
    setPersona("default");
    setSessionUI(true);
    resetIdleTimer();
  } catch (e) {
    addMessage("error", e.message);
  } finally {
    state.busy = false;
    $("#startBtn").disabled = false;
  }
}

async function resumeSession(id) {
  try {
    const data = await api(`/api/sessions/${id}`);
    if (data.session.ended_at) {
      localStorage.removeItem("sessionId");
      return;
    }
    state.sessionId = id;
    $("#messages").innerHTML = "";
    addMessage("system", `진행 중이던 상담 #${id}을 이어서 보여드려요.`);
    const emoByTurn = Object.fromEntries(data.emotions.map((e) => [e.turn, e]));
    data.messages.forEach((m) => {
      const emo = emoByTurn[m.turn] || {};
      addMessage(m.role, m.content, m.role === "assistant" ? { persona: emo.persona, crisis: emo.crisis } : {});
    });
    const last = data.emotions[data.emotions.length - 1];
    if (last) {
      setPersona(last.persona);
      renderEmotionBars(last);
    }
    $("#sessionLabel").textContent = `상담 #${id} 진행 중`;
    $("#memoryList").innerHTML = "";
    $("#memoryList").appendChild(el("li", "empty", "새로고침으로 목록이 비었어요. 다음 메시지부터 로그에서 확인할 수 있어요."));
    setSessionUI(true);
    resetIdleTimer();
  } catch {
    localStorage.removeItem("sessionId");
  }
}

async function sendMessage() {
  const input = $("#input");
  const text = input.value.trim();
  if (!text || state.busy || !state.sessionId) return;
  state.busy = true;
  input.value = "";
  $("#sendBtn").disabled = true;
  const bubble = addMessage("user", text);
  showTyping(true);
  try {
    const data = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({ session_id: state.sessionId, message: text }),
    });
    showTyping(false);
    if (data.pii_rules.length) {
      bubble.textContent = data.user_message_masked;
      bubble.appendChild(el("div", "msg-meta", `🔒 개인정보(${data.pii_rules.join(", ")})를 가려서 저장했어요`));
    }
    const meta = data.persona === "empathetic" ? "공감 모드로 답했어요" : "";
    addMessage("assistant", data.reply, { persona: data.persona, crisis: data.crisis, meta });
    speakReply(data.reply);
    if (data.summary_refreshed) addMessage("system", `대화가 길어져 이번 상담 요약을 갱신했어요 (${data.turn}턴)`);
    if (data.reminder) loadReminders();
    setPersona(data.persona);
    renderEmotionBars(data.emotion);
    $("#logBox").textContent = data.logs.join("\n");
  } catch (e) {
    showTyping(false);
    addMessage("error", e.message);
    if (voice.mode) listenSoon(); // 음성 대화 중 오류가 나도 다시 들을 수 있게
  } finally {
    state.busy = false;
    $("#sendBtn").disabled = !state.sessionId;
    input.focus();
    resetIdleTimer();
  }
}

async function endSession() {
  if (!state.sessionId || state.busy) return;
  state.busy = true;
  const id = state.sessionId;
  setSessionUI(false);
  $("#startBtn").disabled = true;
  addMessage("system", "상담을 마무리하고 오늘 이야기를 요약해 기억으로 저장하는 중…");
  try {
    const data = await api(`/api/sessions/${id}/end`, { method: "POST" });
    if (data.memory) {
      const m = data.memory;
      const card = addMessage("saved", "");
      card.appendChild(el("strong", "", "기억이 저장됐어요 — 다음 상담에서 이어서 이야기할 수 있어요"));
      card.appendChild(el("div", "", `요약: ${m.summary}`));
      card.appendChild(el("div", "", `핵심 주제: ${m.key_topics.join(", ") || "-"}`));
      if (m.notable_facts.length) card.appendChild(el("div", "", `기억할 사실: ${m.notable_facts.join(" / ")}`));
      const avg = Object.entries(m.sentiment_avg).map(([k, v]) => `${LABEL[k]} ${v}`).join(" · ");
      card.appendChild(el("div", "", `평균 감정: ${avg}`));
      appendMemoryDetails(card, m);
    } else {
      addMessage("system", "대화가 없어 저장할 기억이 없어요.");
    }
    $("#sessionLabel").textContent = `상담 #${id} 종료됨`;
  } catch (e) {
    addMessage("error", e.message);
  } finally {
    state.sessionId = null;
    localStorage.removeItem("sessionId");
    clearTimeout(state.idleTimer);
    state.busy = false;
    $("#startBtn").disabled = false;
    setPersona("default");
  }
}

$("#startBtn").addEventListener("click", startSession);
$("#endBtn").addEventListener("click", endSession);
$("#composer").addEventListener("submit", (e) => {
  e.preventDefault();
  sendMessage();
});
$("#input").addEventListener("keydown", (e) => {
  // 한글 입력 중(조합 중) Enter는 무시해야 글자가 두 번 전송되지 않는다
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    sendMessage();
  }
});

// ── 감정 대시보드 ──────────────────────────────────────
async function loadDashboard() {
  const select = $("#sessionSelect");
  const sessions = (await api("/api/sessions")).filter((s) => s.turn_count > 0);
  const previous = Number(select.value);
  select.innerHTML = "";
  if (!sessions.length) {
    select.appendChild(el("option", "", "대화가 있는 상담이 아직 없어요"));
    $("#statCards").innerHTML = "";
    $("#legend").innerHTML = "";
    $("#chart").innerHTML = '<p class="empty">상담에서 메시지를 보내면 그래프가 그려져요</p>';
    $("#emotionTable").innerHTML = "";
    return;
  }
  sessions.forEach((s) => {
    const opt = el("option", "", `상담 #${s.id} · ${fmtTime(s.started_at)} · ${s.turn_count}턴${s.ended_at ? "" : " (진행 중)"}`);
    opt.value = s.id;
    select.appendChild(opt);
  });
  const pick = sessions.find((s) => s.id === previous) || sessions.find((s) => s.id === state.sessionId) || sessions[0];
  select.value = pick.id;
  await renderDashboard(pick.id);
}

async function renderDashboard(id) {
  if (!id) return;
  let data;
  try {
    data = await api(`/api/sessions/${id}`);
  } catch (e) {
    $("#chart").innerHTML = "";
    $("#chart").appendChild(el("p", "empty", `불러오지 못했어요: ${e.message}`));
    return;
  }
  const rows = data.emotions;
  const st = data.stats;
  const cards = $("#statCards");
  cards.innerHTML = "";
  const empTurns = rows.filter((r) => r.persona === "empathetic").length;
  const crisisTurns = rows.filter((r) => r.crisis).length;
  [
    ["부정 감정 평균", st.negativity?.avg, `${rows.length}턴 기준`],
    ["부정 감정 최고", st.negativity?.max, `${st.negativity?.peak_turn}턴에서 가장 높았어요`],
    ["부정 감정 최저", st.negativity?.min, ""],
    ["슬픔 평균", st.sadness?.avg, `최고 ${st.sadness?.max} (${st.sadness?.peak_turn}턴)`],
    ["공감 모드 턴", empTurns, `전체 ${rows.length}턴 중 · 위기 감지 ${crisisTurns}회`],
  ].forEach(([label, value, sub]) => {
    const c = el("div", "stat");
    c.appendChild(el("div", "label", label));
    c.appendChild(el("div", "value", typeof value === "number" && !Number.isInteger(value) ? value.toFixed(2) : String(value ?? "-")));
    c.appendChild(el("div", "sub", sub));
    cards.appendChild(c);
  });
  renderLegend(rows);
  drawChart(rows);
  renderTable(rows);
}

function renderLegend(rows) {
  const legend = $("#legend");
  legend.innerHTML = "";
  SERIES.forEach((s) => {
    const label = el("label");
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = s.on;
    cb.addEventListener("change", () => {
      s.on = cb.checked;
      drawChart(rows);
    });
    const sw = el("span", "swatch");
    sw.style.background = s.color;
    label.append(cb, sw, document.createTextNode(s.label));
    legend.appendChild(label);
  });
  const band = el("span");
  band.append(el("span", "band-swatch"), document.createTextNode(" 공감 모드 턴"));
  band.style.display = "inline-flex";
  band.style.alignItems = "center";
  band.style.gap = "6px";
  legend.appendChild(band);
}

const SVG_NS = "http://www.w3.org/2000/svg";
function svg(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
  return node;
}

function drawChart(rows) {
  const box = $("#chart");
  box.innerHTML = "";
  if (!rows.length) {
    box.innerHTML = '<p class="empty">아직 감정 기록이 없어요</p>';
    return;
  }
  const W = Math.max(box.clientWidth, 480);
  const H = 300;
  const m = { t: 14, r: 96, b: 34, l: 40 };
  const turns = rows.map((r) => r.turn);
  const t0 = Math.min(...turns), t1 = Math.max(...turns);
  const x = (t) => (t1 === t0 ? m.l + (W - m.l - m.r) / 2 : m.l + ((t - t0) / (t1 - t0)) * (W - m.l - m.r));
  const y = (v) => m.t + (1 - v) * (H - m.t - m.b);
  const step = t1 === t0 ? 40 : (W - m.l - m.r) / (t1 - t0);

  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "턴별 감정 변화 선 그래프" });

  // 공감 모드 턴 음영
  rows.filter((r) => r.persona === "empathetic").forEach((r) =>
    root.appendChild(svg("rect", {
      x: x(r.turn) - step / 2, y: m.t, width: step, height: H - m.t - m.b, fill: "#fbefe6",
    }))
  );
  // 격자 + y축 눈금
  [0, 0.25, 0.5, 0.75, 1].forEach((v) => {
    root.appendChild(svg("line", { x1: m.l, x2: W - m.r, y1: y(v), y2: y(v), stroke: v === 0 ? "#c2c2c2" : "#e7e7e7", "stroke-width": 1 }));
    const t = svg("text", { x: m.l - 8, y: y(v) + 4, "text-anchor": "end", "font-size": 11, fill: "#666" });
    t.textContent = v.toFixed(2).replace(/0$/, "");
    root.appendChild(t);
  });
  // 공감 기준선 0.7
  root.appendChild(svg("line", { x1: m.l, x2: W - m.r, y1: y(0.7), y2: y(0.7), stroke: "#8a8a8a", "stroke-dasharray": "4 4", "stroke-width": 1 }));
  // x축 눈금 (턴이 많으면 건너뛰기)
  const every = Math.ceil(turns.length / 14);
  turns.forEach((t, i) => {
    if (i % every !== 0 && i !== turns.length - 1) return;
    const lbl = svg("text", { x: x(t), y: H - m.b + 18, "text-anchor": "middle", "font-size": 11, fill: "#666" });
    lbl.textContent = `${t}턴`;
    root.appendChild(lbl);
  });

  // 선 + 점
  const visible = SERIES.filter((s) => s.on);
  const ends = [];
  visible.forEach((s) => {
    const d = rows.map((r, i) => `${i ? "L" : "M"}${x(r.turn)},${y(r[s.key])}`).join(" ");
    root.appendChild(svg("path", { d, fill: "none", stroke: s.color, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
    rows.forEach((r) =>
      root.appendChild(svg("circle", { cx: x(r.turn), cy: y(r[s.key]), r: 4, fill: s.color, stroke: "#fff", "stroke-width": 2 }))
    );
    const last = rows[rows.length - 1];
    // 끝점 이름표는 4개 이하일 때만 (많으면 범례로 충분)
    if (visible.length <= 4) ends.push({ text: s.label, y: y(last[s.key]), fill: "#1d2422", size: 12 });
  });
  ends.push({ text: "공감 기준 0.7", y: y(0.7), fill: "#666", size: 11 });
  // 오른쪽 이름표: 위→아래로 14px 간격을 확보한 뒤, 아래로 넘치면 위로 다시 밀어 올린다
  const GAP = 16, bottom = H - m.b;
  ends.sort((a, b) => a.y - b.y);
  for (let i = 1; i < ends.length; i++) ends[i].y = Math.max(ends[i].y, ends[i - 1].y + GAP);
  if (ends[ends.length - 1].y > bottom) {
    ends[ends.length - 1].y = bottom;
    for (let i = ends.length - 2; i >= 0; i--) ends[i].y = Math.min(ends[i].y, ends[i + 1].y - GAP);
  }
  ends.forEach((e) => {
    const t = svg("text", { x: W - m.r + 10, y: e.y + 4, "font-size": e.size, fill: e.fill });
    t.textContent = e.text;
    root.appendChild(t);
  });

  // 마우스 올리면 세로선 + 툴팁
  const cross = svg("line", { y1: m.t, y2: H - m.b, stroke: "#9a9a9a", "stroke-width": 1, visibility: "hidden" });
  root.appendChild(cross);
  const hit = svg("rect", { x: m.l - step / 2, y: 0, width: W - m.l - m.r + step, height: H, fill: "transparent" });
  root.appendChild(hit);
  const tip = $("#tooltip");
  hit.addEventListener("mousemove", (ev) => {
    const rect = root.getBoundingClientRect();
    const px = ((ev.clientX - rect.left) / rect.width) * W;
    const r = rows.reduce((best, cur) => (Math.abs(x(cur.turn) - px) < Math.abs(x(best.turn) - px) ? cur : best));
    cross.setAttribute("x1", x(r.turn));
    cross.setAttribute("x2", x(r.turn));
    cross.setAttribute("visibility", "visible");
    tip.innerHTML = "";
    const title = el("div", "", `${r.turn}턴${r.persona === "empathetic" ? " · 공감 모드" : ""}${r.crisis ? " · 위기 감지" : ""}`);
    title.style.fontWeight = "600";
    title.style.marginBottom = "4px";
    tip.appendChild(title);
    SERIES.forEach((s) => {
      const row = el("div", "row");
      const name = el("span");
      const dot = el("span", "dot");
      dot.style.background = s.color;
      name.append(dot, document.createTextNode(" " + s.label));
      row.append(name, el("span", "", r[s.key].toFixed(2)));
      tip.appendChild(row);
    });
    tip.hidden = false;
    const panel = $(".chart-panel").getBoundingClientRect();
    const left = rect.left - panel.left + (x(r.turn) / W) * rect.width;
    tip.style.left = `${Math.min(left + 14, panel.width - 180)}px`;
    tip.style.top = `${rect.top - panel.top + 20}px`;
  });
  hit.addEventListener("mouseleave", () => {
    cross.setAttribute("visibility", "hidden");
    tip.hidden = true;
  });
  box.appendChild(root);
}

function renderTable(rows) {
  const table = $("#emotionTable");
  table.innerHTML = "";
  const head = el("tr");
  ["턴", ...SERIES.map((s) => s.label), "말투", "위기", "개인정보"].forEach((h) => head.appendChild(el("th", "", h)));
  table.appendChild(head);
  rows.forEach((r) => {
    const tr = el("tr");
    tr.appendChild(el("td", "num", r.turn));
    SERIES.forEach((s) => tr.appendChild(el("td", "num", r[s.key].toFixed(2))));
    const p = el("td");
    p.appendChild(el("span", `badge ${r.persona === "empathetic" ? "emp" : ""}`, r.persona));
    tr.appendChild(p);
    const c = el("td");
    if (r.crisis) c.appendChild(el("span", "badge crisis", "감지"));
    else c.textContent = "-";
    tr.appendChild(c);
    tr.appendChild(el("td", "", r.pii_masked ? "가림" : "-"));
    table.appendChild(tr);
  });
}

$("#sessionSelect").addEventListener("change", (e) => renderDashboard(Number(e.target.value)));
$("#refreshDash").addEventListener("click", loadDashboard);
window.addEventListener("resize", () => {
  if ($("#tab-dashboard").classList.contains("active")) {
    const id = Number($("#sessionSelect").value);
    if (id) renderDashboard(id);
  }
});

// ── 기억 관리 (검색 · 수정 · 삭제) ─────────────────────────
let memoryQuery = "";

// 검색어와 같은 글자를 노란색으로 표시한다 (innerHTML 없이 안전하게)
function highlight(parent, text, terms) {
  const lower = text.toLowerCase();
  let pos = 0;
  while (pos < text.length) {
    let best = null;
    terms.forEach((t) => {
      const i = lower.indexOf(t, pos);
      if (i !== -1 && (best === null || i < best.i)) best = { i, len: t.length };
    });
    if (!best) break;
    parent.appendChild(document.createTextNode(text.slice(pos, best.i)));
    parent.appendChild(el("mark", "", text.slice(best.i, best.i + best.len)));
    pos = best.i + best.len;
  }
  parent.appendChild(document.createTextNode(text.slice(pos)));
}

function memoryCard(m, terms) {
  const c = el("div", "mcard");
  const head = el("div", "head");
  head.append(el("span", "", `${m.date} · 상담 #${m.session_id}`), el("span", "", `${m.turn_count}턴`));
  c.appendChild(head);
  const p = el("p");
  highlight(p, m.summary, terms);
  c.appendChild(p);
  if (m.key_quote) {
    const q = el("div", "mem-line quote");
    highlight(q, `“${m.key_quote}”`, terms);
    c.appendChild(q);
  }
  appendMemoryDetails(c, m);
  const tags = el("div", "tags");
  m.key_topics.forEach((t) => {
    const tag = el("span", "tag");
    highlight(tag, t, terms);
    tags.appendChild(tag);
  });
  c.appendChild(tags);
  if (m.notable_facts.length) {
    const ul = el("ul");
    m.notable_facts.forEach((f) => {
      const li = el("li");
      highlight(li, f, terms);
      ul.appendChild(li);
    });
    c.appendChild(ul);
  }
  const senti = Object.entries(m.sentiment_avg).map(([k, v]) => `${LABEL[k]} ${v}`).join(" · ");
  c.appendChild(el("div", "senti", `평균 감정: ${senti || "-"}`));
  if (m.edited_at) c.appendChild(el("div", "edited", `✏ ${fmtTime(m.edited_at)}에 수정됨`));
  const actions = el("div", "actions");
  const editBtn = el("button", "btn small", "수정");
  const delBtn = el("button", "btn small danger", "삭제");
  editBtn.addEventListener("click", () => c.replaceWith(memoryEditor(m, terms)));
  delBtn.addEventListener("click", async () => {
    if (!confirm("이 기억을 지울까요? 지운 기억은 되돌릴 수 없고, 다음 상담에서 AI가 더 이상 떠올리지 않아요.")) return;
    try {
      await api(`/api/memories/${m.id}`, { method: "DELETE" });
      await loadMemories();
    } catch (e) {
      warn("지우지 못했어요", e);
    }
  });
  actions.append(editBtn, delBtn);
  c.appendChild(actions);
  return c;
}

function memoryEditor(m, terms) {
  const c = el("div", "mcard editing");
  c.appendChild(el("div", "head", `${m.date} · 상담 #${m.session_id} — 기억 고치기`));
  const form = el("div", "editform");
  const field = (label, node, hint) => {
    form.appendChild(el("label", "", label));
    form.appendChild(node);
    if (hint) form.appendChild(el("p", "hint", hint));
    return node;
  };
  const summary = field("요약", Object.assign(el("textarea"), { rows: 3, value: m.summary, maxLength: 600 }));
  const topics = field("핵심 주제", Object.assign(el("input"), { value: m.key_topics.join(", ") }), "쉼표(,)로 나눠 적어요");
  const facts = field("기억할 사실", Object.assign(el("textarea"), { rows: 3, value: m.notable_facts.join("\n") }), "한 줄에 하나씩 적어요");
  const quote = field("핵심 한마디", Object.assign(el("input"), { value: m.key_quote, maxLength: 200 }));
  const follow = field("다음에 물어볼 것", Object.assign(el("input"), { value: m.follow_up, maxLength: 200 }));
  const err = el("div", "editerr");
  form.appendChild(err);
  c.appendChild(form);
  form.appendChild(el("p", "hint", "고친 글에도 전화번호·이메일·주소 등은 자동으로 가려서 저장해요."));
  const actions = el("div", "actions");
  const save = el("button", "btn small primary", "저장");
  const cancel = el("button", "btn small", "취소");
  cancel.addEventListener("click", () => c.replaceWith(memoryCard(m, terms)));
  save.addEventListener("click", async () => {
    save.disabled = true;
    err.textContent = "";
    try {
      await api(`/api/memories/${m.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          summary: summary.value,
          key_topics: topics.value.split(",").map((t) => t.trim()).filter(Boolean),
          notable_facts: facts.value.split("\n").map((t) => t.trim()).filter(Boolean),
          key_quote: quote.value,
          follow_up: follow.value,
        }),
      });
      await loadMemories();
    } catch (e) {
      err.textContent = e.message;
      save.disabled = false;
    }
  });
  actions.append(save, cancel);
  c.appendChild(actions);
  return c;
}

async function loadMemories() {
  const q = memoryQuery.trim();
  const memories = await api(`/api/memories${q ? `?q=${encodeURIComponent(q)}` : ""}`);
  const terms = q.toLowerCase().split(/\s+/).filter(Boolean);
  const cards = $("#memoryCards");
  cards.innerHTML = "";
  $("#memoryCount").textContent = q ? `“${q}” 검색 결과 ${memories.length}개` : memories.length ? `저장된 기억 ${memories.length}개` : "";
  if (!memories.length) {
    cards.appendChild(el("p", "empty", q ? "검색 결과가 없어요. 다른 단어로 찾아보세요." : "아직 저장된 기억이 없어요. 상담을 마치고 '상담 종료'를 누르면 저장돼요."));
  }
  memories.forEach((m) => cards.appendChild(memoryCard(m, terms)));
}

let searchTimer = null;
$("#memorySearch").addEventListener("input", (e) => {
  memoryQuery = e.target.value;
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => loadMemories().catch((ex) => warn("검색하지 못했어요", ex)), 250);
});

async function loadAdmin() {
  const [, sessions] = await Promise.all([loadMemories(), api("/api/sessions")]);
  const table = $("#sessionTable");
  table.innerHTML = "";
  const head = el("tr");
  ["상담", "시작", "종료", "턴 수", "상태"].forEach((h) => head.appendChild(el("th", "", h)));
  table.appendChild(head);
  sessions.forEach((s) => {
    const tr = el("tr", "clickable");
    tr.title = "눌러서 저장된 대화 보기";
    tr.append(el("td", "", `#${s.id}`), el("td", "", fmtTime(s.started_at)), el("td", "", fmtTime(s.ended_at)), el("td", "num", s.turn_count));
    const st = el("td");
    st.appendChild(el("span", `badge ${s.ended_at ? "" : "open"}`, s.ended_at ? "종료" : "진행 중"));
    tr.appendChild(st);
    tr.addEventListener("click", () => showTranscript(s.id));
    table.appendChild(tr);
  });
}

async function showTranscript(id) {
  const data = await api(`/api/sessions/${id}`);
  $("#transcriptPanel").hidden = false;
  $("#transcriptTitle").textContent = `상담 #${id} 저장된 대화 (개인정보는 가려진 상태)`;
  const box = $("#transcript");
  box.innerHTML = "";
  data.messages.forEach((m) => box.appendChild(Object.assign(el("div", `msg ${m.role}`), { textContent: m.content })));
  $("#transcriptPanel").scrollIntoView({ behavior: "smooth" });
}

$("#refreshAdmin").addEventListener("click", loadAdmin);

// ── 음성 대화 (브라우저 내장 음성 인식 STT · 음성 합성 TTS) ───────────
// PyTorch나 모델 파일을 따로 설치하지 않고, 크롬/엣지에 들어 있는 기능을 쓴다.
// 주의: 크롬/엣지의 음성 인식은 말소리를 브라우저 회사 서버로 보내 글자로 바꾼다.
const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
const synth = window.speechSynthesis;
const voice = { rec: null, listening: false, mode: false, speak: false, retries: 0, base: "" };

function setVoiceStatus(text) { $("#voiceStatus").textContent = text; }

function koVoice() {
  return synth ? synth.getVoices().find((v) => v.lang && v.lang.toLowerCase().startsWith("ko")) : null;
}

// 소리로 읽기 좋게 다듬는다 (안내 문구·기호 제거)
function speakable(text) {
  return text
    .split("\n\n※")[0]
    .replace(/\(데모 모드 답변이에요[^)]*\)/g, "")
    .replace(/[•☎⏰💭↪🔒]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function cancelVoice() {
  voice.listening = false;
  if (voice.rec) { try { voice.rec.abort(); } catch { /* 이미 멈춤 */ } }
  if (synth) synth.cancel();
  $("#micBtn").classList.remove("listening");
}

function speakReply(text, done) {
  const next = done || (() => voice.mode && listenSoon());
  if (!synth || !voice.speak) return done ? done() : (voice.mode && listenSoon());
  try {
    synth.cancel();
    const chunks = (speakable(text).match(/[^.!?。\n]+[.!?。]?/g) || []).map((c) => c.trim()).filter(Boolean);
    if (!chunks.length) return next();
    chunks.forEach((chunk, i) => {
      const u = new SpeechSynthesisUtterance(chunk);
      u.lang = "ko-KR";
      const v = koVoice();
      if (v) u.voice = v;
      if (i === chunks.length - 1) u.onend = u.onerror = () => { setVoiceStatus(""); next(); };
      synth.speak(u);
    });
    setVoiceStatus("🔊 답변을 읽는 중…");
  } catch {
    // 읽어 주기가 안 돼도 대화는 글자로 계속 된다
    setVoiceStatus("이 브라우저에서는 답변을 소리로 읽지 못했어요.");
    next();
  }
}

function listenSoon() {
  if (voice.mode && state.sessionId && !state.busy) setTimeout(startListening, 300);
}

function startListening() {
  if (!SpeechRec || !state.sessionId || state.busy || voice.listening) return;
  if (!localStorage.getItem("voicePrivacyOk")) {
    if (!confirm("음성 입력은 브라우저(크롬/엣지)가 내 말소리를 외부 서버로 보내 글자로 바꿔요.\n상담 내용이 그 회사로 전달될 수 있어요. 계속할까요?")) {
      $("#voiceMode").checked = voice.mode = false;
      return;
    }
    localStorage.setItem("voicePrivacyOk", "1");
  }
  if (synth) synth.cancel(); // AI 목소리를 마이크가 다시 듣지 않게
  const rec = new SpeechRec();
  rec.lang = "ko-KR";
  rec.interimResults = true;
  rec.continuous = false;
  voice.rec = rec;
  voice.base = $("#input").value ? $("#input").value.trim() + " " : "";
  let finalText = "";
  rec.onstart = () => {
    voice.listening = true;
    $("#micBtn").classList.add("listening");
    setVoiceStatus("🎤 듣고 있어요… 말씀해 주세요");
  };
  rec.onresult = (ev) => {
    let interim = "";
    finalText = "";
    for (let i = 0; i < ev.results.length; i++) {
      (ev.results[i].isFinal ? (finalText += ev.results[i][0].transcript) : (interim += ev.results[i][0].transcript));
    }
    $("#input").value = voice.base + finalText + interim;
  };
  rec.onerror = (ev) => {
    if (ev.error === "not-allowed" || ev.error === "service-not-allowed") {
      setVoiceStatus("마이크 사용이 막혀 있어요. 주소창의 마이크 아이콘에서 허용해 주세요.");
      $("#voiceMode").checked = voice.mode = false;
    } else if (ev.error === "no-speech") {
      setVoiceStatus("말소리가 들리지 않았어요.");
    } else if (ev.error !== "aborted") {
      setVoiceStatus(`음성 인식 오류: ${ev.error}`);
    }
  };
  rec.onend = () => {
    const wasListening = voice.listening;
    voice.listening = false;
    $("#micBtn").classList.remove("listening");
    if (!wasListening || !state.sessionId) return;
    const text = $("#input").value.trim();
    if (finalText && voice.mode) {
      voice.retries = 0;
      sendMessage();           // 음성 대화 모드: 말이 끝나면 바로 보낸다
    } else if (finalText) {
      setVoiceStatus("글자로 바뀐 내용을 확인하고 '보내기'를 눌러 주세요.");
    } else if (voice.mode && voice.retries < 2) {
      voice.retries += 1;      // 말이 없었으면 두 번까지 다시 듣는다
      listenSoon();
    } else if (voice.mode) {
      $("#voiceMode").checked = voice.mode = false;
      setVoiceStatus("한동안 말소리가 없어 음성 대화 모드를 껐어요.");
    } else if (!text) {
      setVoiceStatus("");
    }
  };
  try {
    rec.start();
  } catch {
    setVoiceStatus("음성 인식을 시작하지 못했어요. 잠시 뒤 다시 눌러 주세요.");
  }
}

$("#micBtn").addEventListener("click", () => {
  if (voice.listening) { voice.rec.stop(); return; } // 다시 누르면 말하기를 마친 것으로 본다
  startListening();
});
$("#voiceMode").addEventListener("change", (e) => {
  voice.mode = e.target.checked;
  voice.retries = 0;
  if (voice.mode) {
    $("#speakToggle").checked = voice.speak = true;
    $("#speakToggle").disabled = true;
    if (state.sessionId && !state.busy) startListening();
  } else {
    $("#speakToggle").disabled = false;
    cancelVoice();
    setVoiceStatus("");
  }
});
$("#speakToggle").addEventListener("change", (e) => {
  voice.speak = e.target.checked;
  localStorage.setItem("speakOn", voice.speak ? "1" : "");
  if (!voice.speak && synth) synth.cancel();
  setVoiceStatus("");
});

function initVoice() {
  if (synth) synth.onvoiceschanged = () => {}; // 목소리 목록은 비동기로 채워진다
  $("#micBtn").hidden = !SpeechRec;
  if (!SpeechRec) {
    $("#voiceMode").disabled = true;
    setVoiceStatus("이 브라우저는 음성 입력을 지원하지 않아요. 크롬이나 엣지에서 열어 보세요. (글자 입력은 그대로 쓸 수 있어요)");
  }
  if (!synth) {
    $("#speakToggle").disabled = true;
    $("#voiceMode").disabled = true;
  } else if (localStorage.getItem("speakOn")) {
    $("#speakToggle").checked = voice.speak = true;
  }
}
initVoice();

// ── 알림 예약 ─────────────────────────────────────────
let inboxTimer = null;

function pad(n) { return String(n).padStart(2, "0"); }
function toLocalInput(d) {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
function fmtDue(iso) {
  const d = new Date(iso);
  const h = d.getHours();
  return `${d.getMonth() + 1}월 ${d.getDate()}일 ${h < 12 ? "오전" : "오후"} ${h % 12 || 12}시${d.getMinutes() ? ` ${d.getMinutes()}분` : ""}`;
}

function resetReminderInput() {
  const soon = new Date(Date.now() + 10 * 60 * 1000); // 기본값: 10분 뒤
  $("#reminderTime").min = toLocalInput(new Date());
  $("#reminderTime").value = toLocalInput(soon);
}

async function loadReminders() {
  const list = $("#reminderList");
  let rows;
  try {
    rows = await api("/api/reminders");
  } catch { return; }
  list.innerHTML = "";
  if (!rows.length) {
    list.appendChild(el("li", "empty", "예약한 알림이 없어요"));
    return;
  }
  rows.forEach((r) => {
    const li = el("li");
    const row = el("div", "row");
    const left = el("div");
    left.appendChild(el("span", "when", fmtDue(r.due_at)));
    left.appendChild(document.createTextNode(" "));
    left.appendChild(el("span", `state ${r.status}`, r.status === "sent" ? "도착함" : "대기 중"));
    row.appendChild(left);
    if (r.status === "pending") {
      const cancel = el("button", "btn small", "취소");
      cancel.addEventListener("click", async () => {
        try {
          await api(`/api/reminders/${r.id}`, { method: "DELETE" });
        } catch (e) {
          warn("취소하지 못했어요", e);
        }
        loadReminders();
      });
      row.appendChild(cancel);
    }
    li.appendChild(row);
    if (r.note) li.appendChild(el("div", "body", `메모: ${r.note}`));
    if (r.status === "sent" && r.message) li.appendChild(el("div", "body", r.message));
    list.appendChild(li);
  });
}

function showToast(text) {
  const t = $("#toast");
  t.textContent = text;
  t.hidden = false;
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => (t.hidden = true), 12000);
}
$("#toast").addEventListener("click", () => ($("#toast").hidden = true));

// 서버가 먼저 보낸(시간이 된) 알림을 가져와 화면에 보여준다
async function checkInbox() {
  if (!state.user) return;
  let items;
  try {
    items = await api("/api/reminders/inbox");
  } catch { return; }
  for (const r of items) {
    addMessage("assistant", r.message, { meta: "⏰ 예약해 둔 알림이에요" }).classList.add("reminder");
    showToast(r.message);
    if ("Notification" in window && Notification.permission === "granted") {
      new Notification("마음기록 알림", { body: r.message.slice(0, 120) });
    }
    if (typeof speakReply === "function") speakReply(r.message);
    try {
      await api(`/api/reminders/${r.id}/seen`, { method: "POST" });
    } catch { /* 다음 확인 때 다시 시도 */ }
  }
  if (items.length) loadReminders();
}

$("#reminderForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = $("#reminderMsg");
  msg.textContent = "";
  try {
    const r = await api("/api/reminders", {
      method: "POST",
      body: JSON.stringify({ due_at: $("#reminderTime").value, note: $("#reminderNote").value }),
    });
    msg.textContent = `✔ ${fmtDue(r.due_at)}에 알려 드릴게요.`;
    $("#reminderNote").value = "";
    resetReminderInput();
    loadReminders();
  } catch (ex) {
    msg.textContent = ex.message;
  }
});

function updateNotifyButton() {
  $("#notifyBtn").hidden = !("Notification" in window) || Notification.permission !== "default";
}
$("#notifyBtn").addEventListener("click", async () => {
  await Notification.requestPermission();
  updateNotifyButton();
});

document.addEventListener("app:login", () => {
  resetReminderInput();
  updateNotifyButton();
  loadReminders();
  checkInbox(); // 꺼져 있는 동안 도착한 알림도 바로 보여준다
  clearInterval(inboxTimer);
  inboxTimer = setInterval(checkInbox, 10000);
});
document.addEventListener("app:logout", () => {
  clearInterval(inboxTimer);
  $("#reminderList").innerHTML = '<li class="empty">예약한 알림이 없어요</li>';
  $("#reminderMsg").textContent = "";
});

init();
