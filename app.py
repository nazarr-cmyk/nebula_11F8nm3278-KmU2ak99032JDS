"""Nebula: неофициальный клиент-оболочка для Steam. Запуск: python app.py"""
import json, os, re, secrets, sys, threading, time, webbrowser, queue
import webview
import local
import subprocess, tempfile
import updater
from concurrent.futures import ThreadPoolExecutor
import urllib.request as rq
from urllib.parse import urlencode, urlparse, parse_qs
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

PORT = 8777
BASE = f"http://127.0.0.1:{PORT}"
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
DATA = Path(os.getenv("APPDATA") or Path.home()) / "Nebula"
DATA.mkdir(parents=True, exist_ok=True)
CFG = DATA / "config.json"
cfg = json.loads(CFG.read_text("utf-8")) if CFG.exists() else {}
nonce = secrets.token_urlsafe(16)
info, online, pending, jobs = {}, {}, set(), queue.Queue()
steam_win, wallet, quiet, tagnames = None, "", 0, {}
VERSION = (ROOT / "version.txt").read_text().strip() if (ROOT / "version.txt").exists() else "dev"

def update():
    """Скачать свежий установщик, запустить и закрыться."""
    _, assets = updater.latest()
    exe = Path(tempfile.mkdtemp()) / "NebulaSetup.exe"
    updater.download(assets["NebulaSetup.exe"], exe)
    subprocess.Popen([str(exe), "--update"], cwd=str(exe.parent))
    threading.Timer(1, lambda: [w.destroy() for w in list(webview.windows)]).start()

def get(url, **q):
    with rq.urlopen(url + ("?" + urlencode(q) if q else ""), timeout=15) as r:
        return json.load(r)

def items(ids):
    """Названия, обложки, теги и цены пачками по 50 игр."""
    need = [int(i) for i in ids if i not in info]
    for n in range(0, len(need), 50):
        req = {"ids": [{"appid": i} for i in need[n:n + 50]],
               "context": {"language": "russian", "country_code": "DE"},
               "data_request": {"include_assets": True, "include_basic_info": True, "include_tag_count": 20}}
        r = get("https://api.steampowered.com/IStoreBrowseService/GetItems/v1/", input_json=json.dumps(req))
        for x in r["response"].get("store_items", []):
            if x.get("success") != 1 or "appid" not in x:
                continue
            a = x.get("assets", {})
            url = lambda k: a.get(k) and "https://shared.akamai.steamstatic.com/store_item_assets/" + a["asset_url_format"].replace("${FILENAME}", a[k])
            buy = x.get("best_purchase_option", {})
            info[str(x["appid"])] = dict(name=x.get("name"), cover=url("library_capsule") or url("header"),
                header=url("header"), hero=url("library_hero") or url("header"), tags=x.get("tagids", []),
                cats=x.get("categories", {}).get("supported_player_categoryids", []),
                price=buy.get("formatted_final_price") or ("Бесплатно" if x.get("is_free") else ""),
                off=buy.get("discount_pct", 0))

def game(a):
    """Всё для страницы игры. Если один источник не ответил, остальные всё равно покажем."""
    api, st = "https://api.steampowered.com/", "https://store.steampowered.com/"
    me = dict(key=cfg.get("key"), appid=a)
    calls = {
        "d": lambda: get(st + "api/appdetails", appids=a, l="russian", cc="de")[a]["data"],
        "reviews": lambda: get(st + "appreviews/" + a, json=1, language="all", purchase_type="all", num_per_page=1, l="russian")["query_summary"],
        "texts": lambda: get(st + "appreviews/" + a, json=1, language="russian", purchase_type="all", num_per_page=8)["reviews"],
        "online": lambda: get(api + "ISteamUserStats/GetNumberOfCurrentPlayers/v1/", appid=a)["response"]["player_count"],
        "news": lambda: get(api + "ISteamNews/GetNewsForApp/v2/", appid=a, count=5, maxlength=1)["appnews"]["newsitems"],
        "schema": lambda: get(api + "ISteamUserStats/GetSchemaForGame/v2/", l="russian", **me)["game"]["availableGameStats"]["achievements"],
        "mine": lambda: get(api + "ISteamUserStats/GetPlayerAchievements/v1/", steamid=cfg["steamid"], **me)["playerstats"]["achievements"],
        "rare": lambda: get(api + "ISteamUserStats/GetGlobalAchievementPercentagesForApp/v2/", gameid=a)["achievementpercentages"]["achievements"],
    }
    def safe(f):
        try:
            return f()
        except Exception:
            return None
    with ThreadPoolExecutor(8) as ex:
        out = dict(zip(calls, ex.map(safe, calls.values())))
    if not tagnames:
        r = safe(lambda: get(api + "IStoreService/GetTagList/v1/", language="russian"))
        tagnames.update({t["tagid"]: t["name"] for t in (r or {}).get("response", {}).get("tags", [])})
    safe(lambda: items([a]))
    out["tags"] = [tagnames[t] for t in info.get(a, {}).get("tags", []) if t in tagnames][:10]
    return out

def library():
    """Игры на аккаунте."""
    r = get("https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/", key=cfg["key"],
            steamid=cfg["steamid"], include_appinfo=1, include_played_free_games=1)
    return r["response"].get("games", [])

def charts():
    """Самые популярные игры по онлайну."""
    return get("https://api.steampowered.com/ISteamChartsService/GetGamesByConcurrentPlayers/v1/")["response"]["ranks"]

def store(q):
    """Поиск по магазину, а без запроса витрина."""
    st = "https://store.steampowered.com/api/"
    if q:
        return get(st + "storesearch/", term=q, l="russian", cc="de")
    return get(st + "featuredcategories/", l="russian", cc="de")

def worker():
    while True:
        a = jobs.get()
        try:
            r = get("https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/", appid=a)
            online[a] = (r["response"].get("player_count", 0), time.time())
        except Exception:
            online[a] = (0, time.time())
        pending.discard(a)
        time.sleep(0.3)

def steam_window(url, hidden=False):
    """Настоящий сайт Steam. hidden: тихо обновить баланс в фоне."""
    global steam_win, quiet
    quiet = time.time() if hidden else 0
    if steam_win is None:
        steam_win = webview.create_window("Nebula · магазин Steam", url, width=1100, height=780, hidden=hidden)
        def closed():
            global steam_win
            steam_win = None
        steam_win.events.closed += closed
    else:
        steam_win.load_url(url)
        if not hidden:
            steam_win.show()

def watch_wallet():
    global wallet, quiet
    while True:
        time.sleep(2)
        try:
            if not steam_win:
                continue
            v = ""
            if (steam_win.get_current_url() or "").startswith("https://store.steampowered.com/"):
                v = (steam_win.evaluate_js("(document.querySelector('#header_wallet_balance, .accountData.price')||{}).textContent||''") or "").strip()
            wallet = v or wallet
            if quiet and v:
                quiet = 0
                steam_win.destroy()
            elif quiet and time.time() - quiet > 10:  # нужен вход: показываем окно
                quiet = 0
                steam_win.show()
        except Exception:
            pass

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def send(self, body, code=200, kind="application/json", **headers):
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body if isinstance(body, bytes) else json.dumps(body).encode())

    def do_GET(self):
        if self.headers.get("Host") != f"127.0.0.1:{PORT}":
            return self.send({}, 403)
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        ret = f"{BASE}/auth?n={nonce}"
        try:
            if u.path == "/":
                self.send((ROOT / "ui.html").read_bytes(), kind="text/html")
            elif u.path == "/login":
                ns = "http://specs.openid.net/auth/2.0"
                p = {"openid.ns": ns, "openid.mode": "checkid_setup", "openid.return_to": ret,
                     "openid.realm": BASE, "openid.identity": ns + "/identifier_select",
                     "openid.claimed_id": ns + "/identifier_select"}
                self.send({}, 302, Location="https://steamcommunity.com/openid/login?" + urlencode(p))
            elif u.path == "/auth":
                p = {k: v for k, v in q.items() if k.startswith("openid.")}
                p["openid.mode"] = "check_authentication"
                with rq.urlopen("https://steamcommunity.com/openid/login", urlencode(p).encode(), timeout=15) as r:
                    ok = "is_valid:true" in r.read().decode()
                m = re.fullmatch(r"https://steamcommunity\.com/openid/id/(\d{17})", q.get("openid.claimed_id", ""))
                if not (ok and m and q.get("openid.return_to") == ret):
                    return self.send({"error": "Steam не подтвердил вход"}, 403)
                cfg["steamid"] = m[1]
                CFG.write_text(json.dumps(cfg))
                self.send({}, 302, Location="/")
            elif u.path == "/api/me":
                self.send({"login": "steamid" in cfg, "key": "key" in cfg})
            elif u.path == "/api/library":
                self.send(library())
            elif u.path == "/api/charts":
                self.send(charts())
            elif u.path == "/api/store":
                self.send(store(q.get("q", "")))
            elif u.path == "/api/meta":
                ids = [a for a in q.get("ids", "").split(",") if a.isdigit()]
                items(ids)
                if q.get("online"):
                    for a in ids:
                        if time.time() - online.get(a, (0, 0))[1] > 900 and a not in pending:
                            pending.add(a)
                            jobs.put(a)
                self.send({a: {**info[a], **({"online": online[a][0]} if a in online else {})} for a in ids if a in info})
            elif u.path == "/api/game" and q.get("id", "").isdigit():
                self.send(game(q["id"]))
            elif u.path == "/api/update":
                tag = updater.latest()[0]
                self.send({"current": VERSION, "latest": tag, "newer": VERSION not in ("dev", tag)})
            elif u.path == "/api/local":
                self.send(local.games())
            elif u.path == "/api/activity":
                self.send(local.activity())
            elif u.path == "/api/wallet":
                self.send({"balance": wallet})
            else:
                self.send({}, 404)
        except Exception as e:
            print(e)
            self.send({"error": f"Steam не ответил ({e}). Проверь ключ и интернет."}, 502)

    def do_POST(self):
        # свой заголовок не даёт чужим сайтам менять настройки
        if self.headers.get("Host") != f"127.0.0.1:{PORT}" or self.headers.get("X-Nebula") != "1":
            return self.send({}, 403)
        d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "open" in d:
            a = str(int(d.get("id", 0)))
            pages = {"wallet": "account/", "funds": "steamaccount/addfunds", "page": f"app/{a}"}
            if d["open"] == "refresh":
                steam_window("https://store.steampowered.com/account/", hidden=True)
            elif d["open"] in pages:
                steam_window("https://store.steampowered.com/" + pages[d["open"]])
            else:
                try:
                    if d["open"] == "update":
                        update()
                    elif d["open"] == "play":
                        local.play(a)
                    elif d["open"] == "install":
                        items([a])
                        local.install(a, info.get(a, {}).get("name") or f"app_{a}")
                    elif d["open"] == "uninstall":
                        local.uninstall(a)
                    elif d["open"] == "resume":
                        local.steam("-silent")
                except Exception as e:
                    return self.send({"error": str(e)}, 500)
            return self.send({})
        if d.get("logout"):
            cfg.clear()
        else:
            cfg["key"] = str(d.get("key", "")).strip()
        CFG.write_text(json.dumps(cfg))
        self.send({})

server = ThreadingHTTPServer(("127.0.0.1", PORT), H)
for job in (server.serve_forever, worker, watch_wallet):
    threading.Thread(target=job, daemon=True).start()
webview.create_window("Nebula", BASE, width=1360, height=860, min_size=(900, 600), background_color="#0c0d0f")
webview.start(private_mode=False, storage_path=str(DATA / "web"))
