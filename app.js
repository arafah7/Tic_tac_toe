const state = {
  profile: null,
  currentGame: null,
  waiting: false,
  snapshot: null,
};

const $ = (selector) => document.querySelector(selector);
const boardEl = $("#board");
const messageEl = $("#message");
const queueButton = $("#queueButton");
const leaveButton = $("#leaveButton");
const profileForm = $("#profileForm");
const nameInput = $("#nameInput");
const avatarInput = $("#avatarInput");

function saveLocalProfile(profile) {
  localStorage.setItem("tictac-profile", JSON.stringify(profile));
}

function loadLocalProfile() {
  try {
    return JSON.parse(localStorage.getItem("tictac-profile"));
  } catch {
    return null;
  }
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
  });
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.error || "Something went wrong.");
  }
  return data;
}

function mySymbol(game) {
  if (!state.profile || !game) return null;
  if (game.players.X.id === state.profile.id) return "X";
  if (game.players.O.id === state.profile.id) return "O";
  return null;
}

function findMyLiveGame(snapshot) {
  if (!state.profile || !snapshot) return null;
  return snapshot.activeGames.find((game) => {
    return game.players.X.id === state.profile.id || game.players.O.id === state.profile.id;
  });
}

function renderProfile() {
  const badge = $("#profileBadge");
  const card = $("#profileCard");
  if (!state.profile) {
    badge.textContent = "Guest";
    card.innerHTML = `<div class="avatar">?</div><div><strong>No profile yet</strong><span>Create one to play online.</span></div>`;
    queueButton.disabled = true;
    return;
  }
  badge.textContent = "Ready";
  nameInput.value = state.profile.name;
  avatarInput.value = state.profile.avatar;
  queueButton.disabled = false;
  card.innerHTML = `
    <div class="avatar">${state.profile.avatar}</div>
    <div>
      <strong>${escapeHtml(state.profile.name)}</strong>
      <span>${state.profile.wins}W ${state.profile.losses}L ${state.profile.draws}D</span>
    </div>
  `;
}

function renderBoard() {
  const game = state.currentGame;
  boardEl.innerHTML = "";
  for (let index = 0; index < 9; index += 1) {
    const button = document.createElement("button");
    button.className = "cell";
    button.type = "button";
    button.textContent = game ? game.board[index] : "";
    button.setAttribute("aria-label", `Square ${index + 1}`);
    if (game?.winLine?.includes(index)) button.classList.add("win");
    button.disabled = !canMove(game, index);
    button.addEventListener("click", () => playMove(index));
    boardEl.appendChild(button);
  }
}

function canMove(game, index) {
  if (!game || game.status !== "playing" || game.board[index]) return false;
  return mySymbol(game) === game.turn;
}

function renderPlayer(slotId, player, mark) {
  const slot = $(slotId);
  slot.innerHTML = `
    <span class="mark">${mark}</span>
    <strong>${player ? escapeHtml(player.name) : "Open"}</strong>
    <small>${player ? `${player.wins}W ${player.losses}L ${player.draws}D` : `Player ${mark}`}</small>
  `;
}

function renderGame() {
  const game = state.currentGame;
  if (!game) {
    $("#gameTitle").textContent = state.waiting ? "Finding an opponent" : "Waiting for players";
    renderPlayer("#playerX", null, "X");
    renderPlayer("#playerO", null, "O");
    $("#turnIndicator").textContent = state.waiting ? "..." : "-";
    messageEl.textContent = state.waiting
      ? "You are in the queue. Keep this tab open."
      : "Create a profile and jump into the queue.";
    leaveButton.disabled = !state.waiting;
    queueButton.textContent = state.waiting ? "Queued" : "Join online queue";
    renderBoard();
    return;
  }

  const symbol = mySymbol(game);
  $("#gameTitle").textContent = `Room ${game.id}`;
  renderPlayer("#playerX", game.players.X, "X");
  renderPlayer("#playerO", game.players.O, "O");
  $("#turnIndicator").textContent = game.status === "playing" ? `${game.turn} turn` : "Done";
  leaveButton.disabled = true;
  queueButton.textContent = game.status === "playing" ? "In match" : "Play again";
  queueButton.disabled = game.status === "playing" || !state.profile;

  if (game.status === "finished") {
    if (game.winner === "draw") {
      messageEl.textContent = "Draw. Nobody blinked.";
    } else if (game.winner === symbol) {
      messageEl.textContent = "You won. Clean board work.";
    } else {
      messageEl.textContent = `${game.players[game.winner].name} won this one.`;
    }
  } else if (game.turn === symbol) {
    messageEl.textContent = "Your move.";
  } else {
    messageEl.textContent = `Waiting for ${game.players[game.turn].name}.`;
  }
  renderBoard();
}

function renderSnapshot(snapshot) {
  if (!snapshot) return;
  $("#onlineCount").textContent = `${snapshot.leaderboard.filter((player) => player.online).length} online`;
  $("#waitingCount").textContent = `${snapshot.waiting} waiting`;

  const leaderboard = $("#leaderboard");
  leaderboard.innerHTML = snapshot.leaderboard.length
    ? snapshot.leaderboard
        .map((player) => `<li><strong>${escapeHtml(player.name)}</strong><span class="score">${player.wins}W ${player.losses}L ${player.draws}D</span></li>`)
        .join("")
    : `<li><strong>No players yet</strong><span class="score">Be first</span></li>`;

  const rooms = $("#rooms");
  rooms.innerHTML = snapshot.recentGames.length
    ? snapshot.recentGames
        .map((game) => {
          const label = game.status === "playing" ? `${game.turn} to move` : game.winner === "draw" ? "Draw" : `${game.winner} won`;
          return `<div class="room"><strong>${escapeHtml(game.players.X.name)} vs ${escapeHtml(game.players.O.name)}</strong><span class="score">${label}</span></div>`;
        })
        .join("")
    : `<div class="room"><strong>No rooms yet</strong><span class="score">Queue up</span></div>`;
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

async function createProfile(event) {
  event.preventDefault();
  const profile = await api("/api/profile", {
    method: "POST",
    body: JSON.stringify({
      name: nameInput.value,
      avatar: avatarInput.value,
    }),
  });
  state.profile = profile;
  saveLocalProfile(profile);
  renderProfile();
  messageEl.textContent = "Profile saved. You can join the online queue.";
}

async function joinQueue() {
  if (!state.profile) return;
  const result = await api("/api/join", {
    method: "POST",
    body: JSON.stringify({ playerId: state.profile.id }),
  });
  state.waiting = result.waiting;
  if (result.game) {
    state.currentGame = result.game;
    state.waiting = false;
  }
  renderGame();
}

async function leaveQueue() {
  if (!state.profile) return;
  await api("/api/leave", {
    method: "POST",
    body: JSON.stringify({ playerId: state.profile.id }),
  });
  state.waiting = false;
  renderGame();
}

async function playMove(index) {
  if (!state.profile || !state.currentGame) return;
  try {
    const result = await api("/api/move", {
      method: "POST",
      body: JSON.stringify({
        playerId: state.profile.id,
        gameId: state.currentGame.id,
        index,
      }),
    });
    state.currentGame = result.game;
    renderGame();
  } catch (error) {
    messageEl.textContent = error.message;
  }
}

async function restoreProfile() {
  const saved = loadLocalProfile();
  if (!saved?.id) return;
  try {
    state.profile = await api(`/api/profile?id=${encodeURIComponent(saved.id)}`);
  } catch {
    nameInput.value = saved.name || "";
    avatarInput.value = saved.avatar || "X";
    localStorage.removeItem("tictac-profile");
    messageEl.textContent = "Your saved browser profile expired. Save it again to play.";
    return;
  }
  renderProfile();
}

function connectEvents() {
  const source = new EventSource("/events");
  source.onopen = () => {
    $("#connectionStatus").textContent = "Live";
  };
  source.onerror = () => {
    $("#connectionStatus").textContent = "Reconnecting";
  };
  source.onmessage = (message) => {
    const event = JSON.parse(message.data);
    if (event.snapshot) {
      state.snapshot = event.snapshot;
      const liveGame = findMyLiveGame(event.snapshot);
      if (liveGame) {
        state.currentGame = liveGame;
        state.waiting = false;
      } else if (state.currentGame?.status === "playing") {
        state.currentGame = null;
      }
      renderSnapshot(event.snapshot);
      renderGame();
    }
    if (event.game && state.currentGame?.id === event.game.id) {
      state.currentGame = event.game;
      renderGame();
    }
  };
}

profileForm.addEventListener("submit", createProfile);
queueButton.addEventListener("click", joinQueue);
leaveButton.addEventListener("click", leaveQueue);

renderProfile();
renderGame();
restoreProfile();
connectEvents();
