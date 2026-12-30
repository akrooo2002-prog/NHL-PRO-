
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


def _browser_socketio_requests(routes, timeout_ms=45000, raw_dir=None):
    """Collect each route independently through the page-owned Winamax WebSocket.

    One failed match is recorded and never aborts the remaining matches.
    Raw correlated payloads (or a small error record) are saved per route.
    """
    from playwright.sync_api import sync_playwright
    import uuid

    routes = list(routes)
    results, frames = {}, []
    if raw_dir:
        import os
        os.makedirs(raw_dir, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"])
        try:
            context = browser.new_context(locale="fr-FR", timezone_id="Europe/Paris",
                                          viewport={"width": 1400, "height": 900})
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
            page.on("websocket", lambda ws: ws.on("framereceived", lambda frame: frames.append(frame)))
            response = page.goto(HOME_URL, wait_until="domcontentloaded", timeout=90000)
            if response and response.status == 403:
                raise RuntimeError("Winamax/CloudFront HTTP 403 sur la page d'accueil")

            def wait_open():
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    if page.evaluate("() => (window.__winamaxSockets||[]).some(s=>s.readyState===1)"):
                        return
                    page.wait_for_timeout(500)
                raise TimeoutError("Aucun WebSocket Winamax OPEN après 30 s")

            wait_open()
            for route in routes:
                try:
                    if not page.evaluate("() => (window.__winamaxSockets||[]).some(s=>s.readyState===1)"):
                        wait_open()
                    request_id = str(uuid.uuid4())
                    start_index = len(frames)
                    sent = page.evaluate("""([route, requestId]) => {
                        const ws=(window.__winamaxSockets||[]).find(s=>s.readyState===1);
                        if(!ws) return {error:'no_open_websocket'};
                        ws.send('42'+JSON.stringify(['m',{route,requestId,language:'FR'}]));
                        return {sent:true};
                    }""", [route, request_id])
                    if not sent or not sent.get("sent"):
                        raise RuntimeError("envoi impossible: " + str(sent))
                    deadline = time.monotonic() + timeout_ms / 1000
                    last_seen = None
                    processed = start_index
                    merged = {}
                    correlated = 0
                    while time.monotonic() < deadline:
                        new_frames = frames[processed:]
                        processed = len(frames)
                        for frame in new_frames:
                            data = _decode_browser_frame(frame, request_id)
                            if not data:
                                continue
                            correlated += 1
                            last_seen = time.monotonic()
                            for key, value in data.items():
                                if isinstance(value, dict) and isinstance(merged.get(key), dict):
                                    merged[key].update(value)
                                else:
                                    merged[key] = value
                        if correlated and last_seen and time.monotonic()-last_seen >= 2.0:
                            break
                        page.wait_for_timeout(250)
                    if not correlated:
                        raise TimeoutError("aucune trame corrélée pour " + route)
                    merged["_frames_correlated"] = correlated
                    results[route] = merged
                    if raw_dir:
                        import json, os
                        mid = route.split(":",1)[1]
                        with open(os.path.join(raw_dir, "raw_match_"+mid+".json"),"w",encoding="utf-8") as fh:
                            json.dump(merged, fh, ensure_ascii=False)
                except Exception as exc:
                    results[route] = {"_collection_error": f"{type(exc).__name__}: {exc}"}
                    if raw_dir:
                        import json, os
                        mid = route.split(":",1)[1] if ":" in route else "catalog"
                        with open(os.path.join(raw_dir, "raw_match_"+mid+".json"),"w",encoding="utf-8") as fh:
                            json.dump(results[route], fh, ensure_ascii=False)
                    print("Winamax route failed independently:", route, results[route]["_collection_error"], flush=True)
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
    """Refresh Winamax markets independently and retain previous match snapshots."""
    from datetime import datetime, timezone
    import os
    raw_dir = os.environ.get("WINAMAX_RAW_DIR", "raw_runs")
    matches = list_nhl_matches()
    if not matches:
        raise RuntimeError("Winamax: aucun match NHL détecté; anciennes cotes conservées.")

    previous = {}
    previous_path = "data/winamax_nhl_odds.json"
    try:
        with open(previous_path, encoding="utf-8") as fh:
            old = json.load(fh)
        for row in old.get("matches") or []:
            if isinstance(row, dict) and row.get("match_id"):
                previous[str(row["match_id"])] = dict(row)
        # Backward compatibility: older production JSON stored all selections
        # only in the top-level outcomes array, not inside each match entry.
        for outcome in old.get("outcomes") or []:
            if isinstance(outcome, dict) and outcome.get("match_id"):
                mid = str(outcome["match_id"])
                previous.setdefault(mid, {"match_id": mid, "outcomes": []})
                previous[mid].setdefault("outcomes", []).append(outcome)
    except (OSError, ValueError, TypeError):
        old = {}

    routes = ["match:%s" % m["match_id"] for m in matches]
    try:
        payloads = _browser_socketio_requests(routes, timeout_ms=45000, raw_dir=raw_dir)
    except Exception as exc:
        # A page-level failure (for example HTTP 403) must still leave a
        # per-match diagnostic artifact and must not silently erase snapshots.
        import os
        os.makedirs(raw_dir, exist_ok=True)
        error = {"_collection_error": "%s: %s" % (type(exc).__name__, exc)}
        payloads = {}
        for route in routes:
            mid = route.split(":", 1)[1]
            payloads[route] = error
            with open(os.path.join(raw_dir, "raw_match_" + mid + ".json"), "w", encoding="utf-8") as fh:
                json.dump(error, fh, ensure_ascii=False)
        print("Winamax page-level collection failure:", error["_collection_error"], flush=True)
    now = time.time()
    rows, match_results = [], []
    six = ("1 passe ou plus", "2 passes ou plus", "3 passes ou plus",
           "1 point ou plus", "2 points ou plus", "3 points ou plus")
    for i, meta in enumerate(matches):
        mid = str(meta["match_id"])
        prev = previous.get(mid) or {}
        payload = payloads.get("match:" + mid) or {"_collection_error": "missing route result"}
        entry = dict(meta)
        entry["fetched_at"] = datetime.now(timezone.utc).isoformat()
        entry["counts"] = {name: 0 for name in six}
        entry["raw_bets"] = len(payload.get("bets") or {})
        entry["raw_frames_correlated"] = payload.get("_frames_correlated")
        if payload.get("_collection_error"):
            entry["error"] = payload["_collection_error"]
            entry["markets_status"] = ("collection_failed_kept_previous" if prev.get("outcomes")
                                       else "collection_failed_no_previous")
            match_rows = list(prev.get("outcomes") or [])
            if prev.get("fetched_at"):
                entry["kept_previous_fetched_at"] = prev["fetched_at"]
        else:
            match_rows = _rows_from_catalog(mid, payload)
            for name in six:
                entry["counts"][name] = sum(1 for row in match_rows if row.get("target") == name)
            missing = [name for name in six if entry["counts"][name] == 0]
            start = meta.get("start_ts")
            if not missing:
                entry["markets_status"] = "available"
            elif isinstance(start, (int,float)) and start <= now:
                entry["markets_status"] = "live_props_removed"
                if prev.get("outcomes"):
                    match_rows = list(prev["outcomes"])
                    entry["kept_previous_fetched_at"] = prev.get("fetched_at")
            elif isinstance(start, (int,float)) and start-now > 24*3600:
                entry["markets_status"] = "props_not_published_yet"
                if prev.get("outcomes"):
                    match_rows = list(prev["outcomes"])
                    entry["kept_previous_fetched_at"] = prev.get("fetched_at")
            else:
                entry["markets_status"] = "partial_missing:" + ",".join(missing)
                if prev.get("outcomes") and not match_rows:
                    match_rows = list(prev["outcomes"])
                    entry["markets_status"] = "collection_failed_kept_previous"
                    entry["kept_previous_fetched_at"] = prev.get("fetched_at")
        entry["outcomes"] = match_rows
        for row in match_rows:
            row.setdefault("match_id", mid)
            if meta.get("start_ts"):
                row.setdefault("start_iso", datetime.fromtimestamp(meta["start_ts"], timezone.utc).isoformat())
        rows.extend(match_rows)
        match_results.append(entry)
        if progress:
            print("[Winamax %d/%d] %s raw_bets=%s counts=%s status=%s" %
                  (i+1, len(matches), mid, entry["raw_bets"], entry["counts"],
                   entry["markets_status"]), flush=True)

    rows = dedupe(rows)
    if not rows:
        raise RuntimeError("Winamax: aucune cote joueur exploitable; ancien JSON conservé.")
    summary = {name: sum(1 for row in rows if row.get("target") == name) for name in six}
    print("Winamax: %d matchs, %d résultats tarifés, compteurs six marchés=%s" %
          (len(match_results), len(rows), summary), flush=True)
    return {"updated_at": datetime.now(timezone.utc).isoformat(),
            "matches": match_results, "outcomes": rows, "summary": summary}
