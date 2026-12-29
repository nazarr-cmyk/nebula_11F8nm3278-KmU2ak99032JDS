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
    """Игры на аккаунте. Если Steam не отвечает, отдаём сохранённый список."""
    cache = DATA / f"library-{cfg['steamid']}.json"
    try:
        games = get("https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/", key=cfg["key"],
                    steamid=cfg["steamid"], include_appinfo=1, include_played_free_games=1)["response"].get("games", [])
    except Exception:
        if cache.exists():
            return json.loads(cache.read_text("utf-8"))
        raise
    cache.write_text(json.dumps(games), "utf-8")
    return games

def charts():
    """Самые популярные игры по онлайну."""
    return get("https://api.steampowered.com/ISteamChartsService/GetGamesByConcurrentPlayers/v1/")["response"]["ranks"]

def store(q):
    """Поиск по магазину, а без запроса витрина."""
    st = "https://store.steampowered.com/api/"
    if q:
        return get(st + "storesearch/", term=q, l="russian", cc="de")
    return get(st + "featuredcategories/", l="russian", cc="de")

def friends():
    """Друзья: кто в сети и во что играет."""
    api = "https://api.steampowered.com/ISteamUser/"
    try:
        ids = [f["steamid"] for f in get(api + "GetFriendList/v1/", key=cfg["key"], steamid=cfg["steamid"],
                                         relationship="friend")["friendslist"]["friends"]]
    except Exception as e:
        if getattr(e, "code", 0) == 401:
            raise RuntimeError("список друзей скрыт настройками приватности")
        raise
    out = []
    for i in range(0, len(ids), 100):
        out += get(api + "GetPlayerSummaries/v2/", key=cfg["key"], steamids=",".join(ids[i:i + 100]))["response"]["players"]
    return out

def news(ids):
    """Свежие новости по перечисленным играм."""
    def one(a):
        try:
            return get("https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/", appid=a, count=3, maxlength=300)["appnews"]["newsitems"]
        except Exception:
            return []
    with ThreadPoolExecutor(6) as pool:
        found = [n for group in pool.map(one, ids) for n in group]
    return sorted(found, key=lambda n: n["date"], reverse=True)

def profile():
    """Профиль аккаунта: имя, уровень, опыт, блокировки."""
    api, sid = "https://api.steampowered.com/", cfg["steamid"]
    me = get(api + "ISteamUser/GetPlayerSummaries/v2/", key=cfg["key"], steamids=sid)["response"]["players"][0]
    extra = {"badges": lambda: get(api + "IPlayerService/GetBadges/v1/", key=cfg["key"], steamid=sid)["response"],
             "bans": lambda: get(api + "ISteamUser/GetPlayerBans/v1/", key=cfg["key"], steamids=sid)["players"][0]}
    for name, load in extra.items():
        try:
            me[name] = load()
        except Exception:
            me[name] = None
    return me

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

SKIN = """(()=>{if(document.getElementById('nb-bar'))return;
const st=document.createElement('style');
st.textContent=(location.hostname.endsWith('steampowered.com')?'#global_header,.responsive_header,#store_header,#footer,#footer_spacer,.responsive_store_nav_ctn_spacer{display:none!important}':'')
+'#nb-bar{position:fixed;top:0;left:0;right:0;height:48px;z-index:2147483647;display:flex;align-items:center;gap:16px;padding:0 16px;background:#0c0d0f;border-bottom:1px solid #2a2d38;color:#9aa1ad;font:13px system-ui}#nb-bar button{border:0;border-radius:8px;padding:8px 16px;background:linear-gradient(110deg,#6f8cff,#a77bff);color:#fff;font-weight:700;cursor:pointer}body{padding-top:48px!important}';
const bar=document.createElement('div');bar.id='nb-bar';
const back=document.createElement('button');back.textContent='← Назад в Nebula';back.onclick=()=>location.href='BASE_URL';
const host=document.createElement('span');host.textContent='Защищённая страница: '+location.hostname;
bar.append(back,host);document.head.append(st);document.body.append(bar)})()""".replace("BASE_URL", BASE + "/")

def skin():
    """Чужие страницы внутри окна Nebula получают кнопку «Назад»."""
    url = main.get_current_url() or ""
    if url.startswith("https://"):
        main.evaluate_js(SKIN)

def steam_window(url, hidden=False):
    """Сайт Steam в окне Nebula. hidden: тихо обновить баланс в фоне."""
    global steam_win, quiet
    if not hidden:
        threading.Timer(0.2, main.load_url, [url]).start()
        return
    quiet = time.time()
    if steam_win is None:
        steam_win = webview.create_window("Nebula", url, hidden=True)
        def closed():
            global steam_win
            steam_win = None
        steam_win.events.closed += closed
    else:
        steam_win.load_url(url)

def balance_in(window):
    if not (window.get_current_url() or "").startswith("https://store.steampowered.com/"):
        return ""
    return (window.evaluate_js("(document.querySelector('#header_wallet_balance, .accountData.price')||{}).textContent||''") or "").strip()

def watch_wallet():
    global wallet, quiet
    while True:
        time.sleep(2)
        try:
            wallet = balance_in(main) or wallet
            if not steam_win:
                continue
            v = balance_in(steam_win)
            wallet = v or wallet
            if quiet and (v or time.time() - quiet > 10):
                if not v:  # нужен вход: открываем его в окне Nebula
                    main.load_url(steam_win.get_current_url())
                quiet = 0
                steam_win.destroy()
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
            elif u.path == "/api/friends":
                self.send(friends())
            elif u.path == "/api/news":
                self.send(news([int(x) for x in q.get("ids", "").split(",") if x][:12]))
            elif u.path == "/api/profile":
                self.send(profile())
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
            mine = {"profile": "", "edit": "edit/info", "inventory": "inventory/"}
            if d["open"] in mine:
                steam_window(f"https://steamcommunity.com/profiles/{cfg['steamid']}/{mine[d['open']]}")
            elif d["open"] == "wishlist":
                steam_window(f"https://store.steampowered.com/wishlist/profiles/{cfg['steamid']}/?l=russian")
            elif d["open"] == "chat":
                steam_window("https://steamcommunity.com/chat/")
            elif d["open"] == "refresh":
                steam_window("https://store.steampowered.com/account/", hidden=True)
            elif d["open"] in pages:
                steam_window("https://store.steampowered.com/" + pages[d["open"]] + "?l=russian")
            else:
                try:
                    if d["open"] == "update":
                        update()
                    elif d["open"] == "play":
                        local.play(a, str(d.get("args", ""))[:500])
                    elif d["open"] == "folder":
                        local.open_folder(a)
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
main = webview.create_window("Nebula", BASE, width=1360, height=860, min_size=(900, 600), background_color="#0c0d0f")
main.events.loaded += skin
webview.start(private_mode=False, storage_path=str(DATA / "web"))
