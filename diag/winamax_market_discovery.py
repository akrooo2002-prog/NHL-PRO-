#!/usr/bin/env python3
"""Read-only discovery: inspect the real Socket.IO traffic on an NHL match detail page."""
import json, re
from playwright.sync_api import sync_playwright

MATCH_ID = "72910094"
URL = f"https://www.winamax.fr/paris-sportifs/match/{MATCH_ID}"
sent_frames, received_frames, sockets = [], [], []

def clean(frame):
    if isinstance(frame, bytes):
        return frame.decode("utf-8", "ignore")
    return str(frame)

def parse_frame(s):
    raw = s
    while raw and raw[0].isdigit():
        raw = raw[1:]
    try:
        return json.loads(raw[raw.find("["):])
    except Exception:
        return None

def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        context = browser.new_context(locale="fr-FR", timezone_id="Europe/Paris", viewport={"width":1400,"height":900})
        page = context.new_page()
        def on_ws(ws):
            sockets.append(ws.url)
            ws.on("framesent", lambda f: sent_frames.append(clean(f)))
            ws.on("framereceived", lambda f: received_frames.append(clean(f)))
        page.on("websocket", on_ws)
        response = page.goto(URL, wait_until="domcontentloaded", timeout=90000)
        print("MATCH_HTTP", response.status if response else None, flush=True)
        print("INITIAL_URL", page.url, "TITLE", page.title(), flush=True)
        page.wait_for_timeout(20000)
        print("FINAL_URL", page.url, "TITLE", page.title(), "SOCKETS", len(sockets), flush=True)
        print("SOCKET_URLS", json.dumps(sockets, ensure_ascii=False), flush=True)
        browser.close()

    sent = [parse_frame(x) for x in sent_frames]
    received = [parse_frame(x) for x in received_frames]
    sent = [x for x in sent if isinstance(x,list)]
    received = [x for x in received if isinstance(x,list)]
    print("SENT_EVENTS", json.dumps(sent, ensure_ascii=False)[:50000], flush=True)
    summaries=[]
    for x in received:
        if len(x)>1 and isinstance(x[1],dict):
            d=x[1]
            summaries.append({"event":x[0],"keys":sorted(d.keys()),
                "matches":len(d.get("matches") or {}),"bets":len(d.get("bets") or {}),
                "outcomes":len(d.get("outcomes") or {}),"odds":len(d.get("odds") or {}),
                "requestId":d.get("requestId"),"route":d.get("route")})
    print("RECEIVED_SUMMARIES", json.dumps(summaries, ensure_ascii=False), flush=True)
    with open("winamax-market-discovery.json","w",encoding="utf-8") as f:
        json.dump({"url":URL,"sockets":sockets,"sent":sent,"received_summaries":summaries,
                   "received_frames":received_frames},f,ensure_ascii=False,indent=2)
    if not received:
        raise SystemExit("No incoming socket traffic captured")
if __name__=="__main__":
    main()
