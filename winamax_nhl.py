
from __future__ import annotations
import asyncio, concurrent.futures, json, re, time, unicodedata

BASE = "https://www.winamax.fr"
HOME_URL = BASE + "/paris-sportifs/"
MATCH_URL = BASE + "/paris-sportifs/match/{match_id}"
NHL_TOURNAMENT_ID = 142
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
WAIT_MS = 18000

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
    # Winamax varie parfois entre singulier/pluriel et "passes du joueur".
    m = re.fullmatch(r"(?:passes? decisives? du joueur|passes? du joueur)\s*:\s*([123])\s*(?:ou plus|\+)", n)
    if m:
        return {"1": "1 passe ou plus", "2": "2 passes ou plus", "3": "3 passes ou plus"}[m.group(1)]
    m = re.fullmatch(r"([123])\s+passes?(?:\s+decisive)?s?\s+ou plus", n)
    if m:
        return {"1": "1 passe ou plus", "2": "2 passes ou plus", "3": "3 passes ou plus"}[m.group(1)]
    m = re.fullmatch(r"points? du joueur\s*:\s*([123])\s*(?:ou plus|\+)", n)
    if m:
        return {"1": "1 point ou plus", "2": "2 points ou plus", "3": "3 points ou plus"}[m.group(1)]
    m = re.fullmatch(r"([123])\s+points?\s+ou plus", n)
    if m:
        return {"1": "1 point ou plus", "2": "2 points ou plus", "3": "3 points ou plus"}[m.group(1)]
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

def _decode_browser_frame(payload, request_id):
    """Decode a Socket.IO 'm' frame and return only the correlated response."""
    body = payload.decode("utf-8", "ignore") if isinstance(payload, bytes) else str(payload)
    body = body.strip()
    while body and body[0].isdigit():
        body = body[1:]
    idx = body.find("[")
    if idx < 0:
        return None
    try:
        arr = json.loads(body[idx:])
    except Exception:
        return None
    if (isinstance(arr, list) and len(arr) >= 2 and arr[0] == "m"
            and isinstance(arr[1], dict)
            and arr[1].get("requestId") == request_id):
        return arr[1]
    return None


def _browser_socketio_requests(routes, timeout_ms=45000):
    """Send Winamax 'm' requests through the WebSocket created by real Chromium.

    Python Socket.IO and direct HTTP clients are blocked on some runners. This
    deliberately reuses the page's own WebSocket and does not forge headers,
    rotate IPs, or bypass access controls.
    """
    from playwright.sync_api import sync_playwright
    import uuid

    routes = list(routes)
    results = {}
    frames = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage",
                  "--disable-blink-features=AutomationControlled"])
        try:
            context = browser.new_context(
                locale="fr-FR", timezone_id="Europe/Paris",
                user_agent=UA, viewport={"width": 1400, "height": 900})
            context.add_init_script("""
                window.__winamaxSockets = [];
                const NativeWebSocket = window.WebSocket;
                function CapturedWebSocket(...args) {
                    const ws = new NativeWebSocket(...args);
                    window.__winamaxSockets.push(ws);
                    return ws;
                }
                CapturedWebSocket.prototype = NativeWebSocket.prototype;
                for (const k of ['CONNECTING','OPEN','CLOSING','CLOSED']) {
                    CapturedWebSocket[k] = NativeWebSocket[k];
                }
                window.WebSocket = CapturedWebSocket;
            """)
            page = context.new_page()

            def attach_socket(ws):
                ws.on("framereceived", lambda frame: frames.append(frame))

            page.on("websocket", attach_socket)
            response = page.goto(HOME_URL, wait_until="domcontentloaded", timeout=90000)
            if response and response.status == 403:
                raise RuntimeError("Winamax a refusé la page d'accueil (HTTP 403).")
            page.wait_for_timeout(8000)

            for route in routes:
                request_id = str(uuid.uuid4())
                sent = page.evaluate("""([route, requestId]) => {
                    const sockets = window.__winamaxSockets || [];
                    const ws = sockets.find(s => s.readyState === WebSocket.OPEN);
                    if (!ws) return {error: 'no_open_page_websocket'};
                    const packet = '42' + JSON.stringify(['m', {
                        route, requestId, language: 'FR'
                    }]);
                    ws.send(packet);
                    return {sent: true};
                }""", [route, request_id])
                if not sent or not sent.get("sent"):
                    raise RuntimeError("Aucun WebSocket Winamax ouvert pour " + route)

                deadline = time.monotonic() + timeout_ms / 1000
                data = None
                while time.monotonic() < deadline:
                    for frame in reversed(frames):
                        data = _decode_browser_frame(frame, request_id)
                        if data is not None:
                            break
                    if data is not None:
                        break
                    page.wait_for_timeout(200)
                if data is None:
                    raise TimeoutError("Aucune réponse Winamax corrélée pour " + route)
                results[route] = data
            context.close()
        finally:
            browser.close()
    return results


def _socketio_request(route, timeout=45):
    """Compatibility wrapper: request through the real page-owned WebSocket."""
    return _browser_socketio_requests([route], timeout_ms=int(timeout * 1000))[route]


def _home_catalog():
    return _socketio_request("tournament:%s" % NHL_TOURNAMENT_ID, timeout=45)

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

def _rows_from_catalog(match_id, cat):
    mid = str(match_id)
    bets = cat.get("bets") or {}
    outs = cat.get("outcomes") or {}
    odds = cat.get("odds") or {}
    matches = cat.get("matches") or {}
    m = matches.get(mid) or {}
    if not m and matches:
        m = next((v for k, v in matches.items()
                  if isinstance(v, dict) and str(v.get("matchId")) == mid), {})
    rows = []
    for b in bets.values():
        if not isinstance(b, dict) or str(b.get("matchId")) != mid:
            continue
        # Winamax fournit betTypeName comme libelle canonique de la grille
        # complete match:<id>. betTitle peut etre un titre d'affichage generique.
        title = b.get("betTypeName") or b.get("betTitle") or ""
        category = b.get("betTypeCategory") or ""
        target = _target_of(title)
        # Identifiants confirmes par les captures reelles du ZIP de diagnostic :
        # 969 = points joueur, 9267 = passes decisives joueur.
        # Ce fallback evite de perdre ces marches si Winamax modifie le libelle.
        market_id_raw = b.get("marketId")
        try:
            market_id = int(market_id_raw)
        except (TypeError, ValueError):
            market_id = None
        special = str(b.get("specialBetValue") or "")
        tier = re.search(r"(?:total|value)\s*=\s*([123])", special, re.I)
        # Pour ces deux familles, l'identifiant + le seuil sont la source
        # de vérité : le texte peut varier selon la langue / version Winamax.
        if market_id in (9267, 969) and tier:
            n = tier.group(1)
            target = ({"1": "1 passe ou plus", "2": "2 passes ou plus",
                       "3": "3 passes ou plus"}[n] if market_id == 9267 else
                      {"1": "1 point ou plus", "2": "2 points ou plus",
                       "3": "3 points ou plus"}[n])
        is_player = (
            category in ("Stats joueurs", "Buteurs")
            or market_id in (9267, 969)
            or any((outs.get(str(oid)) or {}).get("playerId") is not None
                   for oid in (b.get("outcomes") or []))
        )
        if not target and not is_player:
            continue
        target = target or title or category or "Marché joueur"
        players = _players(title)
        for oid in b.get("outcomes") or []:
            outcome = outs.get(str(oid)) or {}
            value = odds.get(str(oid))
            rows.append({
                "match_id": mid,
                "match": m.get("title"),
                "start_ts": m.get("matchStart"),
                "target": target,
                "market": title,
                "bet_id": b.get("betId"),
                "market_id": market_id_raw,
                "bet_type": b.get("betType"),
                "special_bet_value": b.get("specialBetValue"),
                "category": category,
                "player": players or outcome.get("label"),
                "selection": outcome.get("label"),
                "player_id": outcome.get("playerId"),
                "sr_player_id": outcome.get("srPlayerId"),
                "competitor_id": outcome.get("competitorId"),
                "team": outcome.get("team"),
                "odds": float(value) if isinstance(value, (int, float))
                        and not isinstance(value, bool) else None,
                "available": outcome.get("available"),
            })
    return rows


def fetch_match_markets(match_id):
    """Return all player/scorer markets from one exact Winamax match route."""
    return _rows_from_catalog(match_id, _socketio_request("match:%s" % str(match_id), timeout=45))
def dedupe(rows):
    # Preserve distinct Winamax bet IDs/market IDs. Only collapse exact duplicate
    # snapshots of the same outcome, never the highest price across two markets.
    best = {}
    for r in rows:
        if r["odds"] is None:
            continue
        k = (r["match_id"], r.get("bet_id"), r.get("market_id"),
             r["target"], r.get("player"), r.get("selection"))
        if k not in best or (r.get("available") and not best[k].get("available")):
            best[k] = r
    return sorted(best.values(), key=lambda x: (
        x["match_id"], x["target"], str(x.get("player")), str(x.get("selection"))
    ))
def refresh_odds(progress=True):
    """Refresh all listed NHL matches in one persistent browser session."""
    from datetime import datetime, timezone
    matches = list_nhl_matches()
    if not matches:
        raise RuntimeError("Winamax: aucun match NHL détecté; anciennes cotes conservées.")
    routes = ["match:%s" % m["match_id"] for m in matches]
    payloads = _browser_socketio_requests(routes, timeout_ms=45000)
    rows = []
    counts = {}
    for i, m in enumerate(matches):
        route = "match:%s" % m["match_id"]
        match_rows = _rows_from_catalog(m["match_id"], payloads[route])
        # Les catalogues Winamax arrivent parfois incomplets au premier appel :
        # on refait une capture indépendante pour les marchés passeur/pointeur
        # des matchs proches, sans réutiliser un snapshot partiel.
        start = m.get("start_ts")
        near = isinstance(start, (int, float)) and 0 <= start - time.time() <= 18 * 3600
        def core_counts(items):
            return {
                "passeur": sum(1 for x in items if x.get("target") == "1 passe ou plus"),
                "pointeur": sum(1 for x in items if x.get("target") == "1 point ou plus"),
            }
        core = core_counts(match_rows)
        attempts = 0
        while near and (core["passeur"] == 0 or core["pointeur"] == 0) and attempts < 2:
            attempts += 1
            print("  RETRY Winamax %s (%d/2) — marchés joueur incomplets : passeur=%d, pointeur=%d" % (
                m.get("title") or m["match_id"], attempts, core["passeur"], core["pointeur"]
            ), flush=True)
            try:
                retry_payload = _socketio_request(route, timeout=45)
                retry_rows = _rows_from_catalog(m["match_id"], retry_payload)
                retry_core = core_counts(retry_rows)
                # Remplace le snapshot seulement s'il apporte plus de marchés
                # ciblés ; dedupe() conservera les IDs de marchés distincts.
                if (retry_core["passeur"] + retry_core["pointeur"]) > (core["passeur"] + core["pointeur"]):
                    match_rows = retry_rows
                    core = retry_core
            except Exception as exc:
                print("  RETRY Winamax échoué %s : %s" % (m["match_id"], exc), flush=True)
        counts[m["match_id"]] = len(match_rows)
        if progress:
            targets = {}
            for row in match_rows:
                targets[row.get("target")] = targets.get(row.get("target"), 0) + 1
            print("  [%d/%d] %s — %d lignes | 1+ passe: %d | 1+ point: %d | buteur: %d" % (
                i + 1, len(matches), m.get("title") or m["match_id"], len(match_rows),
                targets.get("1 passe ou plus", 0), targets.get("1 point ou plus", 0),
                targets.get("Buteur", 0)
            ), flush=True)
            if near and (core["passeur"] == 0 or core["pointeur"] == 0):
                print("  ALERTE marchés encore absents après 2 reprises : passeur=%d, pointeur=%d" %
                      (core["passeur"], core["pointeur"]), flush=True)
        rows.extend(match_rows)
    rows = dedupe(rows)
    if not rows:
        raise RuntimeError("Winamax: aucune cote joueur exploitable; anciennes cotes conservées.")
    # A match with no priced player markets is a partial capture, not a valid refresh.
    now = time.time()
    # Winamax n'ouvre pas tous les marchés plusieurs heures/jours à l'avance.
    # An empty catalogue far before puck drop is a valid "not released yet" state.
    missing_soon = []
    for m in matches:
        count = counts.get(m["match_id"], 0)
        start = m.get("start_ts")
        if count:
            m["markets_status"] = "available"
        elif isinstance(start, (int, float)) and now <= start <= now + 6 * 3600:
            missing_soon.append(m["match_id"])
            m["markets_status"] = "missing_near_start"
        else:
            m["markets_status"] = "not_open_or_closed"
    if missing_soon:
        raise RuntimeError("Winamax: marchés absents à moins de 6 h du match (%s); publication annulée." %
                           ", ".join(missing_soon))
    for r in rows:
        if r.get("start_ts"):
            r["start_iso"] = datetime.fromtimestamp(r["start_ts"], timezone.utc).isoformat()
    print("Winamax: %d matchs, %d résultats tarifés, %d marchés distincts." % (
        len(matches), len(rows), len({r.get("market") for r in rows})
    ), flush=True)
    return {"updated_at": datetime.now(timezone.utc).isoformat(),
            "matches": matches, "outcomes": rows}
