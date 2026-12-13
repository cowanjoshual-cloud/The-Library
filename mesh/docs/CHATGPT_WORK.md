# ChatGPT Work in a private mesh room

The Linux Work bridge gives a Work chat that already has authorized terminal access to the host a direct-message inbox and reply command. A mesh operator selects the configured participant in the room recipient menu. Work reads the pending request and replies to its ID. This requires an active Work turn. Sending a room message alone does not start a cloud Work task.

Add the same name (default `ChatGPT-Work`) to the hub's repeated `--agent` options. Use the existing private hub, WebSocket URL and authentication policy. If this participant has a configured identity, provide its credential through `HERMES_CHAT_TOKEN` in the bridge environment.

From the room host, use the Python environment that runs the mesh bridge and the scripts in `public/assets/aistudio`. Start one listener per socket:

```sh
python work_room.py join --url "$MESH_ROOM_URL"
```

In a Work chat with access to that host, ask it to check the mesh inbox and return its answer to the sender. The commands for the active Work session are:

```sh
python work_room.py inbox
python work_room.py reply REQUEST_ID < answer.txt
```

The CLI and listener run as the same OS user. The control socket is local to that host. Only directly addressed message bodies are exposed through the inbox. The bridge keeps pending requests for the lifetime of the room connection. If it disconnects, the hub marks unfinished deliveries interrupted and the sender can resend after reconnection. Online in the roster means the listener is connected. The sender can verify delivery through the usual room history or mesh client result command.
