#!/usr/bin/env python3
"""Read-only discovery of the market requests triggered by opening an NHL match in Winamax."""
import json, re, time
from playwright.sync_api import sync_playwright

URL = "https://www.winamax.fr/paris-sportifs/"
MATCH_ID = "72910094"
MATCH_TITLE = "Montreal Canadiens - Columbus Blue Jackets"
sent_frames, received_frames, sockets = [], [], []

def clean(frame):
    if isinstance(frame, bytes):
        return frame.decode("utf-8", "ignore")
    return str(frame)

def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        context = browser.new_context(locale="fr-FR", timezone_id="Europe/Paris")
        context.add_init_script("""
          window.__diagSockets = [];
          window.__diagSent = [];
          const NativeWebSocket = window.WebSocket;
          window.WebSocket = function(...args) {
            const ws = new NativeWebSocket(...args);
            const nativeSend = ws.send.bind(ws);
            ws.send = function(data) { window.__diagSent.push(String(data)); return nativeSend(data); };
            window.__diagSockets.push(ws);
            return ws;
          };
          window.WebSocket.prototype = NativeWebSocket.prototype;
          for (const k of ['CONNECTING','OPEN','CLOSING','CLOSED']) window.WebSocket[k] = NativeWebSocket[k];
        """)
        page = context.new_page()
        def on_ws(ws):
            sockets.append(ws.url)
            ws.on("framesent", lambda f: sent_frames.append(clean(f)))
            ws.on("framereceived", lambda f: received_frames.append(clean(f)))
        page.on("websocket", on_ws)
        response = page.goto(URL, wait_until="domcontentloaded", timeout=90000)
        print("HOME_HTTP", response.status if response else None, flush=True)
        page.wait_for_timeout(12000)
        links = page.locator("a[href]").evaluate_all("""els => els.map(a => ({
          href:a.href, text:(a.innerText||a.getAttribute('aria-label')||'').trim()
        })).filter(x => x.href.includes('paris-sportifs') && /\\d{5,}/.test(x.href))""")
        print("MATCH_LINKS", json.dumps(links[:60], ensure_ascii=False), flush=True)
        target = next((x for x in links if MATCH_ID in x["href"]), None)
        if target:
            print("CLICK_TARGET", json.dumps(target, ensure_ascii=False), flush=True)
            page.locator("a[href*=\""+MATCH_ID+"\"]").first.click(timeout=10000)
        else:
            print("NO_MATCH_LINK_FOUND: trying visible match text", flush=True)
            try:
                page.get_by_text(MATCH_TITLE, exact=False).first.click(timeout=15000)
                print("CLICKED_VISIBLE_MATCH", flush=True)
            except Exception as e:
                print("VISIBLE_MATCH_CLICK_ERROR", repr(e), flush=True)
        sent_frames.extend(page.evaluate("window.__diagSent || []"))
        page.wait_for_timeout(12000)
        print("FINAL_URL", page.url, "TITLE", page.title(), "SOCKETS", len(sockets), flush=True)
        browser.close()

    def parse_frame(s):
        raw=s
        while raw and raw[0].isdigit(): raw=raw[1:]
        try:
            return json.loads(raw[raw.find("["):])
        except Exception:
            return None
    sent=[parse_frame(x) for x in sent_frames]
    received=[parse_frame(x) for x in received_frames]
    sent=[x for x in sent if isinstance(x,list)]
    received=[x for x in received if isinstance(x,list)]
    print("SENT_EVENTS", json.dumps(sent, ensure_ascii=False)[:20000], flush=True)
    summaries=[]
    for x in received:
        if len(x)>1 and isinstance(x[1],dict):
            d=x[1]
            summaries.append({"event":x[0],"keys":sorted(d.keys()),
              "matches":len(d.get("matches") or {}),"bets":len(d.get("bets") or {}),
              "outcomes":len(d.get("outcomes") or {}),"odds":len(d.get("odds") or {}),
              "requestId":d.get("requestId")})
    print("RECEIVED_SUMMARIES", json.dumps(summaries, ensure_ascii=False), flush=True)
    with open("winamax-market-discovery.json","w",encoding="utf-8") as f:
        json.dump({"links":links,"sockets":sockets,"sent":sent,"received_summaries":summaries,
                   "received_frames":received_frames},f,ensure_ascii=False,indent=2)
    if not received:
        raise SystemExit("No incoming socket traffic captured")
    if not sent:
        print("WARNING: outgoing socket frames were not captured", flush=True)
if __name__=="__main__":
    main()
