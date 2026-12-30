
from __future__ import annotations
import asyncio, concurrent.futures, json, re, time, unicodedata

BASE = "https://www.winamax.fr"
HOME_URL = BASE + "/paris-sportifs/"
MATCH_URL = BASE + "/paris-sportifs/match/{match_id}"
NHL_TOURNAMENT_ID = 142
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
WAIT_MS = 18000
_CATALOG_CACHE = None

TARGETS = [
    ("Buteur", r"^buteur$"),
    ("1 passe ou plus", r"^(?:passes decisives du joueur\s*:\s*1\s*(?:ou plus|\+)|1 passe(?: decisive)? ou plus|au moins 1 passe decisive)$"),
    ("1 point ou plus", r"^(?:points du joueur\s*:\s*1\s*(?:ou plus|\+)|1 point ou plus|au moins 1 point)$"),
    ("2 buts ou plus", r"^marque 2 buts ou plus$"),
    ("3 buts ou plus", r"^marque 3 buts ou plus$"),
    ("2 passes ou plus", r"^passes decisives du joueur : 2 ou plus$"),
    ("3 passes ou plus", r"^passes decisives du joueur : 3 ou plus$"),
    ("2 points ou plus", r"^points du joueur : 2 ou plus$"),
    ("3 points ou plus", r"^points du joueur : 3 ou plus$"),
    ("1er tiers-temps - Buteur", r"^1er tiers-temps - buteur$"),
    ("2e tiers-temps - Buteur", r"^2e tiers-temps - buteur$"),
    ("3e tiers-temps - Buteur", r"^3e tiers-temps - buteur$"),
    ("Double chance buteur", r"^double chance buteur$"),
    ("Triple chance buteur", r"^triple chance buteur$"),
    ("Chaque joueur marque", r"^chaque joueur marque$"),
    ("Buteur et son equipe gagne", r"^buteur et son equipe gagne$"),
    ("Duo buteurs", r"^duo buteurs - "),
    ("Trio buteurs", r"^trio buteurs - "),
]

def _run(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(1) as ex:
        return ex.submit(asyncio.run, coro).result()

def _norm(s):
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s.lower().replace("\u2013", "-")).strip()

def _target_of(title):
    n = _norm(title)
    for label, pat in TARGETS:
        if re.search(pat, n):
            return label
    return None

_MULTI = re.compile(r"^(Duo|Trio) Buteurs\s*-\s*(.+)$", re.I)

def _players(title):
    m = _MULTI.match(title or "")
    if not m:
        return None
    return " + ".join(x.strip() for x in m.group(2).split("+"))

def _merge(d, s):
    for k, v in s.items():
        if isinstance(v, dict) and isinstance(d.get(k), dict):
            _merge(d[k], v)
        else:
            d[k] = v
    return d

def _catalog(blobs):
    cat = {}
    for b in blobs:
        for part in str(b).split("\x1e"):
            p = part.strip()
            if not p.startswith("42"):
                continue
            try:
                arr = json.loads(p[2:])
            except Exception:
                continue
            if isinstance(arr, list) and len(arr) >= 2 and isinstance(arr[1], dict):
                _merge(cat, arr[1])
    return cat

async def _capture(url, wait_ms=WAIT_MS):
    from playwright.async_api import async_playwright
    frames, resps, ws_urls = [], [], []
    dec = lambda p: p.decode("utf-8", "ignore") if isinstance(p, (bytes, bytearray)) else p
    async with async_playwright() as pw:
        br = await pw.chromium.launch(headless=True,
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"])
        ctx = await br.new_context(locale="fr-FR", timezone_id="Europe/Paris",
                                   user_agent=UA, viewport={"width":1400,"height":900})
        page = await ctx.new_page()
        def on_ws(ws):
            ws_urls.append(ws.url)
            ws.on("framereceived", lambda p: frames.append(dec(p)))
        page.on("websocket", on_ws)
        page.on("response", lambda r: resps.append(r) if "socket.io" in r.url else None)
        response = await page.goto(url, wait_until="domcontentloaded", timeout=90000)
        status = response.status if response else None
        if status == 403:
            headers = await response.all_headers()
            request_id = (headers.get("x-amz-cf-id") or headers.get("x-amz-cf-pop")
                          or headers.get("x-cache") or "non fourni")
            raise RuntimeError(
                "Winamax/CloudFront a refusé la page %s (HTTP 403, identifiant %s). "
                "Arrêt immédiat : aucun nouvel essai sur les autres matchs." %
                (url, request_id)
            )
        await page.wait_for_timeout(wait_ms)
        print("Winamax capture:", url, "HTTP", response.status if response else None,
              "final", page.url, "title", await page.title(),
              "websockets", len(ws_urls), "frames", len(frames),
              "socket responses", len(resps), flush=True)
        bodies = []
        for r in resps:
            try:
                bodies.append(await r.text())
            except Exception:
                pass
        await br.close()
    print("Winamax WS samples:", [str(x)[:1200] for x in frames[:6]], flush=True)
    print("Winamax socket response samples:", [str(x)[:500] for x in bodies[:3]], flush=True)
    cat = _catalog(frames + bodies)
    print("Winamax catalogue:", "keys", sorted(cat.keys()),
          "bets", len(cat.get("bets") or {}),
          "outcomes", len(cat.get("outcomes") or {}),
          "odds", len(cat.get("odds") or {}),
          "matches", len(cat.get("matches") or {}), flush=True)
    return cat

def _socketio_request(route, timeout=30):
    """Demande explicitement un catalogue Winamax via l'événement Socket.IO 'm'."""
    import threading
    import uuid
    import socketio

    client = socketio.Client(reconnection=False, logger=False, engineio_logger=False)
    received = threading.Event()
    result = {}
    request_id = str(uuid.uuid4())

    @client.on("m")
    def on_message(data):
        if not isinstance(data, dict):
            return
        if data.get("requestId") not in (None, request_id):
            return
        result.update(data)
        received.set()

    @client.event
    def connect():
        print("Winamax Socket.IO: connecté, demande", route, flush=True)
        client.emit("m", {"requestId": request_id, "route": route})

    try:
        client.connect(
            "https://sports-eu-west-3.winamax.fr",
            transports=["websocket"],
            socketio_path="/uof-sports-server/socket.io/",
            wait_timeout=20,
            headers={"Origin": "https://www.winamax.fr", "User-Agent": UA},
        )
        if not received.wait(timeout):
            raise TimeoutError("Winamax n'a pas répondu à la route " + route)
        return result
    finally:
        if client.connected:
            client.disconnect()

async def _browser_socketio_request(route, timeout=30):
    """Envoie la requête depuis le WebSocket réellement ouvert par Chromium."""
    import uuid
    from playwright.async_api import async_playwright

    request_id = str(uuid.uuid4())
    frames = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        context = await browser.new_context(
            locale="fr-FR", timezone_id="Europe/Paris",
            viewport={"width": 1400, "height": 900},
        )
        await context.add_init_script("""
          window.__winamaxSockets = [];
          const NativeWebSocket = window.WebSocket;
          window.WebSocket = function(...args) {
            const ws = new NativeWebSocket(...args);
            window.__winamaxSockets.push(ws);
            return ws;
          };
          window.__winamaxSocketsNative = NativeWebSocket;
          window.WebSocket.prototype = NativeWebSocket.prototype;
          for (const k of ['CONNECTING','OPEN','CLOSING','CLOSED']) {
            window.WebSocket[k] = NativeWebSocket[k];
          }
        """)
        page = await context.new_page()
        page.on("websocket", lambda ws: ws.on(
            "framereceived", lambda frame: frames.append(
                frame.decode("utf-8", "ignore") if isinstance(frame, bytes) else str(frame)
            )
        ))
        response = await page.goto(HOME_URL, wait_until="domcontentloaded", timeout=90000)
        if response and response.status == 403:
            await browser.close()
            raise RuntimeError("Winamax refuse la page d'accueil (HTTP 403).")
        await page.wait_for_timeout(8000)
        sent = await page.evaluate("""({route, requestId}) => {
          const sockets = window.__winamaxSockets || [];
          const ws = sockets.find(s => s.readyState === WebSocket.OPEN);
          if (!ws) return {ok:false, sockets:sockets.length};
          ws.send('42' + JSON.stringify(['m', {
            route, requestId, language:'FR'
          }]));
          return {ok:true, sockets:sockets.length};
        }""", {"route": route, "requestId": request_id})
        if not sent.get("ok"):
            await browser.close()
            raise RuntimeError("Aucun WebSocket Winamax ouvert dans Chromium.")
        deadline = time.monotonic() + timeout
        result = None
        while time.monotonic() < deadline:
            for frame in frames:
                if request_id not in frame:
                    continue
                raw = frame
                while raw and raw[0].isdigit():
                    raw = raw[1:]
                try:
                    arr = json.loads(raw[raw.find("["):])
                    if isinstance(arr, list) and len(arr) > 1 and isinstance(arr[1], dict):
                        if arr[0] == "m" and arr[1].get("requestId") == request_id:
                            result = arr[1]
                            break
                except Exception:
                    pass
            if result is not None:
                break
            await page.wait_for_timeout(250)
        await browser.close()
    if result is None:
        raise TimeoutError("Aucune réponse Winamax corrélée pour " + route)
    print("Winamax Chromium Socket.IO:", route,
          "matches", len(result.get("matches") or {}),
          "bets", len(result.get("bets") or {}),
          "outcomes", len(result.get("outcomes") or {}),
          "odds", len(result.get("odds") or {}), flush=True)
    return result


def _home_catalog():
    # Un seul snapshot navigateur contient déjà les matchs, marchés, issues et cotes.
    # Le réutiliser évite les pages détail qui sont bloquées en HTTP 403 par CloudFront.
    global _CATALOG_CACHE
    if _CATALOG_CACHE is None:
        _CATALOG_CACHE = _run(_browser_socketio_request(
            "tournament:%s" % NHL_TOURNAMENT_ID, timeout=30
        ))
    return _CATALOG_CACHE

def list_nhl_matches():
    cat = _home_catalog()
    matches = cat.get("matches") or {}
    out = []
    for key, m in matches.items():
        if not isinstance(m, dict):
            continue
        tid = m.get("tournamentId")
        if str(tid) == str(NHL_TOURNAMENT_ID):
            mid = m.get("matchId") or key
            home, away = m.get("competitor1Name"), m.get("competitor2Name")
            # Le snapshot du tournoi contient parfois une ligne de tournoi, pas un match.
            if not home or not away or not str(mid).isdigit():
                continue
            out.append({"match_id": str(mid), "title": m.get("title"),
                        "home": home, "away": away,
                        "start_ts": m.get("matchStart"), "source": "tournamentId"})
    # Winamax envoie parfois uniquement des deltas d'horloge sur la page d'accueil.
    # Dans ce cas, les clés du dictionnaire matches restent des IDs de matchs :
    # on les sonde individuellement et on ne conserve que ceux qui exposent des
    # marchés propres au hockey (passes/points joueur ou tiers-temps).
    if not out:
        candidates = [str(k) for k, v in matches.items()
                      if isinstance(v, dict) and str(k).isdigit()]
        print("Winamax: fallback, sondage de %d IDs candidats" % len(candidates), flush=True)
        for mid in candidates:
            rows = fetch_match_markets(mid)
            hockey_markets = {"2 passes ou plus", "3 passes ou plus",
                              "2 points ou plus", "3 points ou plus",
                              "1er tiers-temps - Buteur", "2e tiers-temps - Buteur",
                              "3e tiers-temps - Buteur"}
            if any(r.get("target") in hockey_markets for r in rows):
                title = next((r.get("match") for r in rows if r.get("match")), "Match NHL " + mid)
                start_ts = next((r.get("start_ts") for r in rows if r.get("start_ts")), None)
                out.append({"match_id": mid, "title": title, "start_ts": start_ts,
                            "source": "market-verification"})
                print("Winamax: NHL confirmé %s — %d lignes" % (title, len(rows)), flush=True)
    return sorted(out, key=lambda x: x["start_ts"] or 0)

def fetch_match_markets(match_id):
    # Les marchés joueurs et leurs cotes sont déjà présents dans le catalogue tournoi.
    # Ne pas ouvrir /match/{id} : CloudFront renvoie HTTP 403 aux runners CI.
    cat = _home_catalog()
    bets = cat.get("bets") or {}
    outs = cat.get("outcomes") or {}
    odds = cat.get("odds") or {}
    m = (cat.get("matches") or {}).get(str(match_id)) or {}
    rows = []
    for b in bets.values():
        if not isinstance(b, dict) or str(b.get("matchId")) != str(match_id):
            continue
        title = b.get("betTitle") or b.get("betTypeName")
        tgt = _target_of(title)
        if not tgt:
            # Diagnostic ciblé des intitulés Winamax proches des marchés 1+.
            norm_title = _norm(title or "")
            if re.search(r"point|passe|assist", norm_title):
                print("Winamax marché non reconnu:", repr(title), flush=True)
            continue
        players = _players(title)
        for oid in b.get("outcomes", []):
            o = outs.get(str(oid)) or {}
            v = odds.get(str(oid))
            rows.append({
                "match_id": match_id, "match": m.get("title"),
                "start_ts": m.get("matchStart"), "target": tgt, "market": title,
                "player": players or o.get("label"), "selection": o.get("label"),
                "odds": float(v) if isinstance(v,(int,float)) and not isinstance(v,bool) else None,
                "available": o.get("available"),
            })
    return rows

def dedupe(rows):
    best = {}
    for r in rows:
        if r["odds"] is None:
            continue
        k = (r["match_id"], r["target"], r["player"], r["selection"])
        if k not in best or r["odds"] > best[k]["odds"]:
            best[k] = r
    return sorted(best.values(), key=lambda x: (x["match_id"], x["target"], str(x["player"])))

def refresh_odds(progress=True):
    from datetime import datetime, timezone
    matches = list_nhl_matches()
    rows = []
    for i, m in enumerate(matches):
        if progress:
            print("  [%d/%d] %s" % (i+1, len(matches), m.get("title") or m["match_id"]), flush=True)
        if i:
            time.sleep(4)
        rows.extend(fetch_match_markets(m["match_id"]))
    rows = dedupe(rows)
    for r in rows:
        if r.get("start_ts"):
            r["start_iso"] = datetime.fromtimestamp(r["start_ts"], timezone.utc).isoformat()
    return {"updated_at": datetime.now(timezone.utc).isoformat(),
            "matches": matches, "outcomes": rows}
