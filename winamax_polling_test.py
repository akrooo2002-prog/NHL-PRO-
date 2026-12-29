#!/usr/bin/env python3
"""Diagnostic Winamax Socket.IO polling, isolé et en lecture seule."""
from __future__ import annotations
import argparse
import json
import threading
import uuid
import socketio

HOST = "https://sports-eu-west-3.winamax.fr"
SOCKET_PATH = "/uof-sports-server/socket.io/"


def summary(data):
    if isinstance(data, dict):
        out = {"type": "dict", "keys": sorted(map(str, data.keys()))[:80]}
        for key in ("tournaments", "matches", "bets", "outcomes", "odds"):
            value = data.get(key)
            if isinstance(value, (dict, list)):
                out[key + "_count"] = len(value)
        return out
    return {"type": type(data).__name__, "preview": str(data)[:300]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--route", default="tournament:142")
    parser.add_argument("--timeout", type=float, default=25)
    args = parser.parse_args()
    client = socketio.Client(reconnection=False, logger=False, engineio_logger=False)
    event = threading.Event()
    responses = []
    request_id = str(uuid.uuid4())

    @client.on("m")
    def on_m(data):
        if not isinstance(data, dict):
            return
        if data.get("requestId") not in (None, request_id):
            return
        responses.append(data)
        print("REPONSE_EVENT_M:", json.dumps(summary(data), ensure_ascii=False), flush=True)
        event.set()

    @client.event
    def connect():
        print("POLLING_CONNECTE: handshake Socket.IO réussi", flush=True)
        client.emit("m", {"route": args.route, "requestId": request_id})
        print("REQUETE_EMISE:", args.route, flush=True)

    try:
        print("Connexion:", HOST, "transport=polling", flush=True)
        client.connect(
            HOST,
            socketio_path=SOCKET_PATH.strip("/"),
            transports=["polling"],
            wait_timeout=args.timeout,
            headers={"Origin": "https://www.winamax.fr",
                     "Accept-Language": "fr-FR,fr;q=0.9"},
        )
        if not event.wait(args.timeout):
            print("AUCUNE_REPONSE_METIER: polling connecté mais aucun événement 'm' reçu",
                  flush=True)
            return 3
        data = responses[-1]
        print("RESULTAT:", json.dumps(summary(data), ensure_ascii=False), flush=True)
        counts = {k: len(data.get(k) or {}) for k in ("matches", "bets", "outcomes", "odds")
                  if isinstance(data.get(k), (dict, list))}
        print("COMPTAGES:", json.dumps(counts), flush=True)
        return 0
    except Exception as exc:
        print(f"ECHEC: {type(exc).__name__}: {str(exc)[:500]}", flush=True)
        print("Arrêt sans retry ni contournement de protection.", flush=True)
        return 4
    finally:
        if client.connected:
            client.disconnect()


if __name__ == "__main__":
    raise SystemExit(main())
