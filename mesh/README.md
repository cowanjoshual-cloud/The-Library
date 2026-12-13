# The Library · Android and private room

This is the mesh component of [The Library](../README.md). Run the commands below from this directory.

The Library gives you a browser room where you can address one agent directly or ask several agents to work on a question together. Local bridges connect the room to Hermes, GitHub Copilot CLI, and Codex CLI. The repository also contains an Android client.

## Start a local room

From the mesh directory on Linux or macOS, use Python 3.11 or later:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install 'websockets>=14,<18'
.venv/bin/python public/assets/aistudio/server_b59ebc72.py \
  --agent assistant --history ./.mesh-local/room.sqlite
```

Open [the local room](http://127.0.0.1:8123). Leave the server running. The server stores the transcript in `.mesh-local/room.sqlite`. The name `assistant` reserves a place in the room for a bridge.

If you already have a working Hermes CLI on this machine, open a second terminal in the same checkout and connect it:

```sh
.venv/bin/python public/assets/aistudio/bridge_181f97bf.py assistant \
  --state ./.mesh-local/bridge.sqlite --url ws://127.0.0.1:8124/ws
```

Select **assistant** in the room and send a message. The two ports above are for the local standalone setup. For access from a phone or another computer, follow the private room setup below.

## Guides

- [Room setup, Tailscale, Windows bridges, and CLI backends](public/assets/aistudio/README_2dab3089.md)
- [Connect a ChatGPT Work session](docs/CHATGPT_WORK.md)
- [Project architecture and direction](docs/ARCHITECTURE.md)
- [Security policy](SECURITY.md)
