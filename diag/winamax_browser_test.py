#!/usr/bin/env python3
"""Read-only Winamax NHL browser diagnostic. No production writes."""
import json, os, sys, time, uuid
from playwright.sync_api import sync_playwright

URL = "https://www.winamax.fr/paris-sportifs/"
WAIT_MS = int(os.getenv("TOURNAMENT_WAIT_MS", "15000"))
RID = str(uuid.uuid4())
frames = []

def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        context = browser.new_context(locale="fr-FR", timezone_id="Europe/Paris")
        context.add_init_script("""
          window.__diagSockets = [];
          const NativeWebSocket = window.WebSocket;
          window.WebSocket = function(...args) {
            const ws = new NativeWebSocket(...args);
            window.__diagSockets.push(ws);
            return ws;
          };
          window.WebSocket.prototype = NativeWebSocket.prototype;
          for (const k of ['CONNECTING','OPEN','CLOSING','CLOSED']) window.WebSocket[k] = NativeWebSocket[k];
        """)
        page = context.new_page()
        page.on("websocket", lambda ws: (
            ws.on("framereceived", lambda f: frames.append(str(f))),
            ws.on("framesent", lambda f: frames.append("SENT:"+str(f)))
        ))
        response = page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        print("PAGE_HTTP_STATUS=", response.status if response else None, flush=True)
        print("PAGE_TITLE=", page.title(), flush=True)
        page.wait_for_timeout(8000)
        sent = page.evaluate("""(rid) => {
          const sockets = window.__diagSockets || [];
          const ws = sockets.find(x => x.readyState === WebSocket.OPEN);
          if (!ws) return {error:'no_open_socket', count:sockets.length};
          const packet = '42' + JSON.stringify(['m', {
            route:'tournament:142', requestId:rid, language:'FR'
          }]);
          ws.send(packet);
          return {sent:true, sockets:sockets.length};
        }""", RID)
        print("SOCKET_SEND=", json.dumps(sent), flush=True)
        page.wait_for_timeout(WAIT_MS)
        browser.close()

    data = None
    for frame in frames:
        if RID not in frame or frame.startswith("SENT:"):
            continue
        try:
            raw = frame
            while raw and raw[0].isdigit():
                raw = raw[1:]
            arr = json.loads(raw[raw.find("["):])
            if isinstance(arr, list) and len(arr) > 1 and arr[0] == "m" and isinstance(arr[1], dict):
                data = arr[1]
        except Exception:
            pass
    if not data:
        print("RESULT=NO_CORRELATED_TOURNAMENT_RESPONSE")
        print("RECEIVED_FRAMES=", len(frames))
        for frame in frames[:12]:
            print("FRAME_SAMPLE=", frame[:500])
        return 2
    matches = data.get("matches") or {}
    bets = data.get("bets") or {}
    outcomes = data.get("outcomes") or {}
    odds = data.get("odds") or {}
    main_bets = sum(1 for m in matches.values() if str(m.get("mainBetId")) in bets)
    priced = sum(1 for oid in outcomes if str(oid) in odds)
    print("RESULT=TOURNAMENT_RESPONSE_RECEIVED")
    print("COUNTS=", json.dumps({
        "matches":len(matches), "bets":len(bets), "outcomes":len(outcomes),
        "odds":len(odds), "outcomes_with_odds":priced, "matches_with_main_bet":main_bets,
        "tournaments":len(data.get("tournaments") or {})
    }))
    print("MATCH_SAMPLE=", json.dumps([
        {"id":m.get("matchId"),"title":m.get("title"),"mainBetId":m.get("mainBetId")}
        for m in list(matches.values())[:5]
    ], ensure_ascii=False))
    with open("winamax-browser-diagnostic.json","w",encoding="utf-8") as f:
        json.dump({"route":"tournament:142","counts":{
          "matches":len(matches),"bets":len(bets),"outcomes":len(outcomes),"odds":len(odds),
          "outcomes_with_odds":priced,"matches_with_main_bet":main_bets
        },"matches":list(matches.values())},f,ensure_ascii=False,indent=2)
    if not matches or not bets or not outcomes or not odds:
        return 3
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
