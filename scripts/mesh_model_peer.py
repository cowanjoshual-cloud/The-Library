#!/usr/bin/env python3
"""Mesh model peer (REDESIGN L6): joins the Library's own mesh hub, advertises
the models it serves, and answers delegated tasks on them with a real
completion.

Any fleet machine can run this to become a first-class lane source — the hub
tracks the advertisement, discovery surfaces one catalog row per model
(`mesh/<peer>::<model>`), and the Library routes `mesh:` model ids back to
this peer through the mesh. No external room server, no Hermes dependency.

Usage (defaults point at the local hub and the local Studio lane):
    python3 scripts/mesh_model_peer.py --name annex
    python3 scripts/mesh_model_peer.py --name laptop --endpoint http://100.x.x.x:8888/v1 --model <id>

Env: MESH_PEER_NAME, MESH_PEER_URL, MESH_PEER_ENDPOINT, MESH_PEER_MODEL.
"""
import argparse
import json
import os
import time
import urllib.request
import uuid

from websockets.sync.client import connect


def discover_model(endpoint, timeout=25):
    try:
        req = urllib.request.Request(endpoint.rstrip("/") + "/models")
        with urllib.request.urlopen(req, timeout=timeout) as res:
            payload = json.loads(res.read().decode())
        models = payload.get("data") or []
        if models:
            return str(models[0].get("id", ""))
    except Exception:
        pass
    # L-61: /v1/models can hang on the server's outbound connectivity check
    # while chat still works. Probe the loaded model id through a minimal
    # chat completion instead — keeps the peer follow-loaded-safe (no pinned
    # id; the advertised id is whatever the server actually loaded).
    body = {"model": "auto", "messages": [{"role": "user", "content": "ok"}],
            "max_tokens": 1, "stream": False}
    req = urllib.request.Request(
        endpoint.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        payload = json.loads(res.read().decode())
    return str(payload.get("model", ""))


def complete(endpoint, model, prompt, max_tokens=800):
    body = {"model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens, "stream": False}
    req = urllib.request.Request(
        endpoint.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as res:
        payload = json.loads(res.read().decode())
    choices = payload.get("choices") or []
    msg = choices[0].get("message", {}) if choices else {}
    answer = msg.get("content") or ""
    if isinstance(answer, list):  # some servers return content parts
        answer = "".join(str(p.get("text", "")) for p in answer if isinstance(p, dict))
    return str(answer).strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--name", default=os.getenv("MESH_PEER_NAME", "mesh-peer"))
    ap.add_argument("--url", default=os.getenv("MESH_PEER_URL",
                                               "ws://127.0.0.1:8765/api/mesh/ws"))
    ap.add_argument("--endpoint", default=os.getenv("MESH_PEER_ENDPOINT",
                                                   "http://127.0.0.1:8888/v1"))
    ap.add_argument("--model", default=os.getenv("MESH_PEER_MODEL", ""),
                    help="model id to serve; discovered from /v1/models when empty")
    ap.add_argument("--advertise", default="",
                    help="extra model ids to advertise (comma-separated)")
    args = ap.parse_args()

    model = args.model
    if not model:
        try:
            model = discover_model(args.endpoint)
        except Exception as exc:
            print(f"[{args.name}] model discovery failed ({type(exc).__name__}); "
                  "serving an honest echo lane", flush=True)
    advertised = [m.strip() for m in args.advertise.split(",") if m.strip()]
    if model:
        advertised.append(model)
    print(f"[{args.name}] advertising {advertised or ['(echo only)']} via {args.url}",
          flush=True)

    backoff = 2
    while True:
        try:
            with connect(args.url, open_timeout=8, close_timeout=2, proxy=None) as ws:
                ws.send(json.dumps({"type": "presence", "name": args.name,
                                    "models": advertised}))
                backoff = 2
                while True:
                    raw = ws.recv(timeout=None)
                    packet = json.loads(raw)
                    kind = packet.get("type")
                    if kind == "welcome":
                        roster = [p.get("name") for p in packet.get("participants", [])]
                        print(f"[{args.name}] on mesh; hub roster: {roster}", flush=True)
                    elif kind == "request" and packet.get("target") == args.name:
                        task = str(packet.get("body", ""))
                        print(f"[{args.name}] delegated task from "
                              f"{packet.get('source')}: {task[:100]!r}", flush=True)
                        if model:
                            try:
                                answer = complete(args.endpoint, model, task)
                                print(f"[{args.name}] answered via endpoint "
                                      f"({len(answer)} chars)", flush=True)
                            except Exception as exc:
                                answer = (f"[{args.name}] endpoint failed "
                                          f"({type(exc).__name__}) — task: {task[:200]}")
                                print(f"[{args.name}] endpoint failed "
                                      f"({type(exc).__name__})", flush=True)
                        else:
                            answer = f"[{args.name} echo] {task[:400]}"
                        ws.send(json.dumps({"type": "reply",
                                            "reply_to": packet.get("id"),
                                            "body": answer}))
        except KeyboardInterrupt:
            print(f"[{args.name}] stopping", flush=True)
            return 0
        except Exception as exc:
            print(f"[{args.name}] mesh unavailable ({type(exc).__name__}); "
                  f"retrying in {backoff}s", flush=True)
            time.sleep(backoff)
            backoff = min(backoff * 2, 30)


if __name__ == "__main__":
    raise SystemExit(main())