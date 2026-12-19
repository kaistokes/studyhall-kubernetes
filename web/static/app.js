// Studyhall front end. Plain JavaScript, no build step: nginx serves this file as-is.
// Every call goes to /api/<service>/..., and nginx forwards it to that service.

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const mmss = (s) => `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;

const store = {
  get: (k) => { try { return localStorage.getItem(k); } catch { return null; } },
  set: (k, v) => { try { v === null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch {} },
};

const state = {
  token: store.get("studyhall-token"),
  user: JSON.parse(store.get("studyhall-user") || "null"),
  view: "focus",
  rooms: [],
  roomId: null,
  session: null,      // the active focus session, if any
  secondsLeft: 0,
  authMode: "login",
};

// ---- API helper ---------------------------------------------------------------
async function api(method, path, body) {
  const res = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json", ...(state.token ? { Authorization: `Bearer ${state.token}` } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  // Record which pod answered, for the load-balancing evidence in the footer.
  const service = path.split("/")[2];
  const pod = res.headers.get("X-Served-By");
  if (pod && $(`pod-${service}`)) $(`pod-${service}`).textContent = pod;
  const web = res.headers.get("X-Web-Pod");
  if (web) $("pod-web").textContent = web;

  if (res.status === 401 && state.token) { logout(); throw new Error("Your session expired. Log in again."); }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = data && data.detail;
    throw new Error(typeof detail === "string" ? detail : `Request failed (${res.status}). Check the form and try again.`);
  }
  return data;
}

function showError(id, err) {
  const el = $(id);
  el.textContent = err ? err.message : "";
  el.hidden = !err;
}

// ---- Sign in and out -----------------------------------------------------------------
function setAuthMode(mode) {
  state.authMode = mode;
  const register = mode === "register";
  $("f-display-wrap").hidden = !register;
  $("auth-submit").textContent = register ? "Create account" : "Log in";
  $("auth-switch-text").textContent = register ? "Already have an account?" : "New here?";
  $("auth-switch").textContent = register ? "Log in" : "Create an account";
  $("f-password").autocomplete = register ? "new-password" : "current-password";
  showError("auth-error", null);
}

$("auth-switch").addEventListener("click", () => setAuthMode(state.authMode === "login" ? "register" : "login"));

$("auth-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const username = $("f-username").value.trim();
  const password = $("f-password").value;
  try {
    const data = state.authMode === "register"
      ? await api("POST", "/api/auth/register", { username, password, display_name: $("f-display").value.trim() || username })
      : await api("POST", "/api/auth/login", { username, password });
    state.token = data.token;
    state.user = data.user;
    store.set("studyhall-token", data.token);
    store.set("studyhall-user", JSON.stringify(data.user));
    $("f-password").value = "";
    enterApp();
  } catch (err) {
    showError("auth-error", err);
  }
});

function logout() {
  state.token = null;
  state.user = null;
  store.set("studyhall-token", null);   // logging out just forgets the token
  store.set("studyhall-user", null);
  $("tabs").hidden = true;
  $("who").hidden = true;
  showView("auth");
}
$("logout").addEventListener("click", logout);

function enterApp() {
  $("tabs").hidden = false;
  $("who").hidden = false;
  $("who-name").textContent = state.user.display_name;
  showView("focus");
  loadRooms();
}

// ---- Views ---------------------------------------------------------------------------
function showView(view) {
  state.view = view;
  for (const v of ["auth", "focus", "rooms", "stats"]) $(`view-${v}`).hidden = v !== view;
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.view === view));
  if (view === "focus") { refreshSession(); loadHistory(); }
  if (view === "rooms") renderRoomList();
  if (view === "rooms" && state.roomId) loadRoom(state.roomId);
  if (view === "stats") loadStats();
}
document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => showView(b.dataset.view)));

// ---- Focus ---------------------------------------------------------------------------
async function refreshSession() {
  try {
    state.session = await api("GET", "/api/focus/sessions/active");
    state.secondsLeft = state.session ? state.session.seconds_left : 0;
    renderSession();
  } catch (err) { showError("focus-error", err); }
}

function renderSession() {
  const s = state.session;
  $("idle").hidden = !!s;
  $("running").hidden = !s;
  if (!s) return;
  const room = state.rooms.find((r) => r.id === s.room_id);
  $("r-where").textContent = room ? `Focusing in ${room.name}` : "Focusing solo";
  $("r-intention").textContent = s.intention;
  tickClock();
}

function tickClock() {
  const s = state.session;
  if (!s) return;
  $("r-clock").textContent = mmss(state.secondsLeft);
  const total = s.planned_minutes * 60;
  $("r-bar").style.width = `${100 * (1 - state.secondsLeft / total)}%`;
  $("r-finish").disabled = state.secondsLeft > 0;
}

$("start-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  showError("focus-error", null);
  try {
    state.session = await api("POST", "/api/focus/sessions", {
      intention: $("s-intention").value.trim(),
      planned_minutes: Number($("s-minutes").value),
      room_id: $("s-room").value || null,
    });
    state.secondsLeft = state.session.seconds_left;
    renderSession();
  } catch (err) { showError("focus-error", err); }
});

async function endSession(action) {
  if (!state.session) return;
  try {
    await api("POST", `/api/focus/sessions/${state.session.id}/${action}`);
    state.session = null;
    renderSession();
    loadHistory();
  } catch (err) { showError("focus-error", err); }
}
$("r-finish").addEventListener("click", () => endSession("complete"));
$("r-abandon").addEventListener("click", () => endSession("abandon"));

async function loadHistory() {
  try {
    const rows = await api("GET", "/api/focus/sessions?limit=10");
    $("history").innerHTML = rows.length ? rows.map((r) => `
      <li><span>${esc(r.intention)}</span>
      <span class="tag">${r.planned_minutes} min · ${r.status} · ${new Date(r.started_at).toLocaleString()}</span></li>`).join("")
      : '<li class="muted">No sessions yet.</li>';
  } catch (err) { showError("focus-error", err); }
}

// ---- Rooms ---------------------------------------------------------------------------
async function loadRooms() {
  try {
    state.rooms = await api("GET", "/api/rooms");
    const select = $("s-room");
    const current = select.value;
    select.innerHTML = '<option value="">Solo</option>' + state.rooms.map((r) => `<option value="${r.id}">${esc(r.name)}</option>`).join("");
    select.value = state.rooms.some((r) => r.id === current) ? current : "";
    renderRoomList();
  } catch (err) { showError("rooms-error", err); }
}

function renderRoomList() {
  $("room-list").innerHTML = state.rooms.length ? state.rooms.map((r) => `
    <li data-id="${r.id}" class="${r.id === state.roomId ? "on" : ""}">
      <span>${esc(r.name)}</span><span class="tag">${r.member_count} members</span></li>`).join("")
    : '<li class="muted">You haven\'t joined a room yet.</li>';
  $("room-list").querySelectorAll("li[data-id]").forEach((li) =>
    li.addEventListener("click", () => { state.roomId = li.dataset.id; renderRoomList(); loadRoom(state.roomId); }));
}

async function loadRoom(id) {
  try {
    const [room, people, board] = await Promise.all([
      api("GET", `/api/rooms/${id}`),
      api("GET", `/api/rooms/${id}/presence`),
      api("GET", `/api/stats/leaderboard?room_id=${id}`),
    ]);
    if (state.roomId !== id) return;          // the user switched rooms while this loaded
    $("room-detail").innerHTML = `
      <h2>${esc(room.name)}</h2>
      <p class="muted">Invite code <span class="code">${esc(room.code)}</span> · ${room.member_count} members</p>
      <h2>Focusing now</h2>
      <ul class="list presence">${people.length ? people.map((p) => `
        <li><span><span class="dot"></span>${esc(p.display_name)} <span class="tag">${esc(p.intention)}</span></span>
        <span class="tag">${mmss(p.seconds_left)} left</span></li>`).join("") : '<li class="muted">Nobody right now.</li>'}</ul>
      <h2 style="margin-top:16px">This week in this room</h2>
      <ol class="board">${boardRows(board)}</ol>
      <p><button id="leave-room">Leave room</button></p>`;
    $("leave-room").addEventListener("click", async () => {
      await api("DELETE", `/api/rooms/${id}/membership`);
      state.roomId = null;
      $("room-detail").innerHTML = '<p class="muted">Pick a room to see who is focusing.</p>';
      loadRooms();
    });
  } catch (err) { showError("rooms-error", err); }
}

function boardRows(board) {
  return board.rows.length ? board.rows.map((r) =>
    `<li class="${state.user && r.user_id === state.user.id ? "me" : ""}">${esc(r.display_name)}<span>${r.minutes} min</span></li>`).join("")
    : '<li class="muted">No finished sessions this week.</li>';
}

$("create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const room = await api("POST", "/api/rooms", { name: $("c-name").value.trim() });
    $("c-name").value = "";
    state.roomId = room.id;
    await loadRooms();
    loadRoom(room.id);
    showError("rooms-error", null);
  } catch (err) { showError("rooms-error", err); }
});

$("join-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const room = await api("POST", "/api/rooms/join", { code: $("j-code").value.trim().toUpperCase() });
    $("j-code").value = "";
    state.roomId = room.id;
    await loadRooms();
    loadRoom(room.id);
    showError("rooms-error", null);
  } catch (err) { showError("rooms-error", err); }
});

// ---- Stats ---------------------------------------------------------------------------
async function loadStats() {
  try {
    const [me, board] = await Promise.all([api("GET", "/api/stats/me"), api("GET", "/api/stats/leaderboard")]);
    $("t-today").textContent = me.today_minutes;
    $("t-week").textContent = me.week_minutes;
    $("t-streak").textContent = me.streak_days;
    $("t-sessions").textContent = me.sessions_completed;
    const max = Math.max(25, ...me.last_7_days.map((d) => d.minutes));
    $("chart").innerHTML = me.last_7_days.map((d) => `
      <div class="col-bar"><div class="fill" style="height:${(100 * d.minutes) / max}%"></div>
      <small>${d.minutes}</small><small>${new Date(d.day + "T00:00").toLocaleDateString(undefined, { weekday: "short" })}</small></div>`).join("");
    $("board-global").innerHTML = boardRows(board);
  } catch (err) { console.error(err); }
}

// ---- Timers: one clock tick a second, live data every 5 seconds -----------------------------
setInterval(() => {
  if (!state.session) return;
  if (state.secondsLeft > 0) state.secondsLeft -= 1;
  tickClock();
}, 1000);

let ticks = 0;
setInterval(() => {
  if (!state.token) return;
  ticks += 1;
  if (state.view === "rooms" && state.roomId) loadRoom(state.roomId);   // presence polling
  if (state.view === "focus" && ticks % 3 === 0) refreshSession();     // re-sync the clock
  if (state.view === "stats" && ticks % 3 === 0) loadStats();
}, 5000);

// ---- Start-up ------------------------------------------------------------------------
const version = window.STUDYHALL_VERSION || "dev";
$("version").textContent = version;
$("version").classList.add(version);   // v2 gets a different badge colour for the rollout demo
if (state.token && state.user) enterApp(); else { setAuthMode("login"); showView("auth"); }
