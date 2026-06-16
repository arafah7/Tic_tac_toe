from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import parse_qs, urlparse
import json
import os
import queue
import random
import re
import threading
import time
import uuid


ROOT = os.path.dirname(os.path.abspath(__file__))
PUBLIC_DIR = os.path.join(ROOT, "public")
DATA_DIR = os.path.join(ROOT, "data")
PROFILES_FILE = os.path.join(DATA_DIR, "profiles.json")
HOST = "0.0.0.0"
PORT = int(os.environ.get("PORT", "8000"))

state_lock = threading.RLock()
profiles = {}
waiting_players = []
games = {}
subscribers = set()

WIN_LINES = (
    (0, 1, 2),
    (3, 4, 5),
    (6, 7, 8),
    (0, 3, 6),
    (1, 4, 7),
    (2, 5, 8),
    (0, 4, 8),
    (2, 4, 6),
)


def load_profiles():
    global profiles
    try:
        with open(PROFILES_FILE, "r", encoding="utf-8") as file:
            saved = json.load(file)
        profiles = {
            player_id: {
                "id": player_id,
                "name": clean_name(player.get("name")),
                "avatar": str(player.get("avatar") or "X")[:2],
                "wins": int(player.get("wins", 0)),
                "losses": int(player.get("losses", 0)),
                "draws": int(player.get("draws", 0)),
                "seen": 0,
            }
            for player_id, player in saved.items()
        }
    except FileNotFoundError:
        profiles = {}
    except Exception as error:
        print(f"Could not load profiles: {error}")
        profiles = {}


def save_profiles():
    os.makedirs(DATA_DIR, exist_ok=True)
    serializable = {
        player_id: {
            "name": player["name"],
            "avatar": player["avatar"],
            "wins": player["wins"],
            "losses": player["losses"],
            "draws": player["draws"],
        }
        for player_id, player in profiles.items()
    }
    temp_file = f"{PROFILES_FILE}.tmp"
    with open(temp_file, "w", encoding="utf-8") as file:
        json.dump(serializable, file, indent=2)
    os.replace(temp_file, PROFILES_FILE)


def public_profile(player):
    return {
        "id": player["id"],
        "name": player["name"],
        "avatar": player["avatar"],
        "wins": player["wins"],
        "losses": player["losses"],
        "draws": player["draws"],
        "online": time.time() - player.get("seen", 0) < 20,
    }


def clean_name(name):
    name = re.sub(r"\s+", " ", str(name or "")).strip()
    return name[:24] or f"Player {random.randint(100, 999)}"


def get_player(player_id):
    with state_lock:
        player = profiles.get(player_id)
        if player:
            player["seen"] = time.time()
        return player


def check_winner(board):
    for a, b, c in WIN_LINES:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a], [a, b, c]
    if all(board):
        return "draw", []
    return None, []


def serialize_game(game):
    players = game["players"]
    return {
        "id": game["id"],
        "board": game["board"],
        "turn": game["turn"],
        "status": game["status"],
        "winner": game.get("winner"),
        "winLine": game.get("winLine", []),
        "createdAt": game["createdAt"],
        "players": {
            "X": public_profile(profiles[players["X"]]),
            "O": public_profile(profiles[players["O"]]),
        },
    }


def snapshot():
    with state_lock:
        active_games = [serialize_game(game) for game in games.values() if game["status"] == "playing"]
        recent_games = sorted(
            [serialize_game(game) for game in games.values()],
            key=lambda game: game["createdAt"],
            reverse=True,
        )[:8]
        leaderboard = sorted(
            [public_profile(player) for player in profiles.values()],
            key=lambda player: (player["wins"], player["draws"], -player["losses"], player["name"].lower()),
            reverse=True,
        )[:12]
        return {
            "profiles": len(profiles),
            "waiting": len(waiting_players),
            "activeGames": active_games,
            "recentGames": recent_games,
            "leaderboard": leaderboard,
        }


def publish(event):
    payload = json.dumps(event)
    dead = []
    for subscriber in list(subscribers):
        try:
            subscriber.put_nowait(payload)
        except Exception:
            dead.append(subscriber)
    for subscriber in dead:
        subscribers.discard(subscriber)


def send_json(handler, status, payload):
    body = json.dumps(payload).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def read_json(handler):
    length = int(handler.headers.get("Content-Length", "0") or 0)
    if length <= 0:
        return {}
    return json.loads(handler.rfile.read(length).decode("utf-8"))


def make_profile(data):
    player_id = str(uuid.uuid4())
    player = {
        "id": player_id,
        "name": clean_name(data.get("name")),
        "avatar": str(data.get("avatar") or "x")[:2],
        "wins": 0,
        "losses": 0,
        "draws": 0,
        "seen": time.time(),
    }
    with state_lock:
        profiles[player_id] = player
        save_profiles()
    publish({"type": "snapshot", "snapshot": snapshot()})
    return player


def join_queue(player_id):
    with state_lock:
        player = profiles.get(player_id)
        if not player:
            return None, "Profile not found."

        player["seen"] = time.time()
        for game in games.values():
            if game["status"] == "playing" and player_id in game["players"].values():
                return serialize_game(game), None

        if player_id in waiting_players:
            return None, None

        opponent_id = next((queued for queued in waiting_players if queued != player_id and queued in profiles), None)
        if not opponent_id:
            waiting_players.append(player_id)
            return None, None

        waiting_players.remove(opponent_id)
        symbols = ["X", "O"]
        random.shuffle(symbols)
        game_id = str(uuid.uuid4())[:8]
        game = {
            "id": game_id,
            "board": [""] * 9,
            "turn": "X",
            "status": "playing",
            "winner": None,
            "winLine": [],
            "players": {
                symbols[0]: opponent_id,
                symbols[1]: player_id,
            },
            "createdAt": time.time(),
        }
        games[game_id] = game
        return serialize_game(game), None


def leave_queue(player_id):
    with state_lock:
        while player_id in waiting_players:
            waiting_players.remove(player_id)


def make_move(player_id, game_id, index):
    with state_lock:
        player = profiles.get(player_id)
        game = games.get(game_id)
        if not player:
            return None, "Profile not found."
        if not game:
            return None, "Game not found."
        if game["status"] != "playing":
            return serialize_game(game), "This game is already over."
        if index < 0 or index > 8 or game["board"][index]:
            return serialize_game(game), "That square is not available."

        symbol = None
        for mark, game_player_id in game["players"].items():
            if game_player_id == player_id:
                symbol = mark
                break
        if not symbol:
            return serialize_game(game), "You are not in this game."
        if game["turn"] != symbol:
            return serialize_game(game), "It is not your turn."

        game["board"][index] = symbol
        winner, win_line = check_winner(game["board"])
        if winner:
            game["status"] = "finished"
            game["winner"] = winner
            game["winLine"] = win_line
            x_player = profiles[game["players"]["X"]]
            o_player = profiles[game["players"]["O"]]
            if winner == "draw":
                x_player["draws"] += 1
                o_player["draws"] += 1
            else:
                victor = profiles[game["players"][winner]]
                defeated = profiles[game["players"]["O" if winner == "X" else "X"]]
                victor["wins"] += 1
                defeated["losses"] += 1
            save_profiles()
        else:
            game["turn"] = "O" if game["turn"] == "X" else "X"

        return serialize_game(game), None


class TicTacHandler(SimpleHTTPRequestHandler):
    def translate_path(self, path):
        parsed_path = urlparse(path).path
        if parsed_path.startswith("/api/") or parsed_path == "/events":
            return parsed_path
        safe_path = parsed_path.lstrip("/") or "index.html"
        return os.path.join(PUBLIC_DIR, safe_path)

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        super().end_headers()

    def log_message(self, format, *args):
        print("[%s] %s" % (self.log_date_time_string(), format % args))

    def do_OPTIONS(self):
        self.send_response(204)
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/state":
            send_json(self, 200, snapshot())
            return
        if parsed.path == "/api/profile":
            player_id = parse_qs(parsed.query).get("id", [""])[0]
            player = get_player(player_id)
            if not player:
                send_json(self, 404, {"error": "Profile not found."})
                return
            send_json(self, 200, public_profile(player))
            return
        if parsed.path == "/events":
            self.handle_events()
            return
        super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            data = read_json(self)
        except Exception:
            send_json(self, 400, {"error": "Invalid JSON."})
            return

        if parsed.path == "/api/profile":
            player = make_profile(data)
            send_json(self, 201, public_profile(player))
            return
        if parsed.path == "/api/join":
            game, error = join_queue(str(data.get("playerId", "")))
            publish({"type": "snapshot", "snapshot": snapshot()})
            if error:
                send_json(self, 400, {"error": error})
                return
            send_json(self, 200, {"game": game, "waiting": game is None})
            return
        if parsed.path == "/api/leave":
            leave_queue(str(data.get("playerId", "")))
            publish({"type": "snapshot", "snapshot": snapshot()})
            send_json(self, 200, {"ok": True})
            return
        if parsed.path == "/api/move":
            game, error = make_move(str(data.get("playerId", "")), str(data.get("gameId", "")), int(data.get("index", -1)))
            publish({"type": "snapshot", "snapshot": snapshot(), "game": game})
            if error:
                send_json(self, 400, {"error": error, "game": game})
                return
            send_json(self, 200, {"game": game})
            return

        send_json(self, 404, {"error": "Unknown endpoint."})

    def handle_events(self):
        events = queue.Queue()
        subscribers.add(events)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        try:
            self.wfile.write(f"data: {json.dumps({'type': 'snapshot', 'snapshot': snapshot()})}\n\n".encode("utf-8"))
            self.wfile.flush()
            while True:
                try:
                    payload = events.get(timeout=15)
                    self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                except queue.Empty:
                    self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()
        except (ConnectionError, OSError):
            pass
        finally:
            subscribers.discard(events)


if __name__ == "__main__":
    load_profiles()
    os.chdir(PUBLIC_DIR)
    server = ThreadingHTTPServer((HOST, PORT), TicTacHandler)
    print(f"TicTac Online running on http://localhost:{PORT}")
    print("Use PORT=9000 python server.py to pick another port.")
    server.serve_forever()
