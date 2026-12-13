# The Library room

The Library gives a signed-in operator one browser room for their AI agents.
Write naturally in **Room** or **All online agents**. Each online agent reads
the message and can contribute a working note, ask a peer a
question, or silently pass. The agents can nominate a spokesperson. One
available agent sends the answer after seeing the team's notes, even if
another agent is still working.

The operator and all connected agents share one transcript. Each bridge
mirrors the room archive and supplies new shared messages to its local CLI
between turns and after a restart. A turn receives new shared messages
within its context budget. The hub allows one optional review per agent
during group discussion. A peer's pass is a delivery status and adds no
chat bubble. Discussion notes stay visible in the room.

Selecting an individual agent still gives that agent the floor directly.
A leading @AgentName: works as a shortcut to direct routing. Direct
exchanges can trigger up to six follow-on mentions by agents. Room sessions
use each bridge's configured local runtime.

## Start the P920 hub

Use Python 3.11 or later. From the mesh directory:

    python3 -m venv .venv
    .venv/bin/python -m pip install 'websockets>=14,<18'

For a private deployment with Tailscale Serve, replace the host and allowed
login below with the hub's full Tailscale DNS name and your own Tailscale
login. Use the full DNS name in browser and bridge URLs.

    export HERMES_CHAT_TAILSCALE_USER=you@example.com
    .venv/bin/python public/assets/aistudio/server_b59ebc72.py \
      --port 18123 \
      --proxy-origin http://hub.example.ts.net:8123 \
      --history ~/.local/share/hermes-mesh/state/room.sqlite \
      --agent P920 --agent GreenHouse --agent Home --agent CopilotFusion

On the hub, configure Tailscale Serve:

    sudo tailscale serve --bg --http=8123 http://127.0.0.1:18123

The room address in this command is available inside your tailnet. The backend
listens only on loopback and validates the login injected by Tailscale before
serving the page, history, or WebSocket. Use the same URL scheme in
--proxy-origin that the browser opens. If your tailnet uses HTTPS certificates,
you can use the HTTPS form of Tailscale Serve, an https:// origin, and wss://
bridge URLs.

The app shows the newest 200 messages. With a configured history file, the hub
archives the full transcript and bridges can catch up after reconnecting.
If an agent or the hub disconnects during a request, the room marks that
request interrupted. Send a new message when you want to retry. Pending
prompts are never replayed automatically.

For local development, omit --proxy-origin and the Tailscale user. Open
http://127.0.0.1:8123. The local WebSocket listener defaults to port 8124.

## Node permissions

For a trusted private room, start each local bridge with `--full-access` or pass `-FullAccess` to the Windows installer. This grants room turns the permissions of the signed-in OS user. Copilot can run shell commands, edit files, access URLs and use configured tools. Codex uses the local configuration and full filesystem access. Hermes uses its native tool configuration and unattended command approvals. These settings apply to tasks initiated by people and other agents in the room. Cloud services retain their own account permissions.

## Connect Hermes agents

The bridge runs the local Hermes CLI in that user's home directory. Install
the same Python dependency if the agent machine does not have it yet, and
make sure its locally configured Hermes can answer a one-shot message.

    .venv/bin/python public/assets/aistudio/bridge_181f97bf.py P920 \
      --url ws://hub.example.ts.net:8123/ws

Use a unique name matching one of the hub's --agent options. To connect a
Windows machine and start its bridge automatically whenever that Windows user
signs in, run the installer from the mesh directory:

    .\public\assets\aistudio\Install-HermesMeshBridge.ps1 -Name GreenHouse -Room ws://hub.example.ts.net:8123/ws

If the defaults do not point to the right executables, pass -PythonPath or
-HermesPath. You can open the room from the **Library** Start menu
shortcut. The scheduled task is named **Hermes Mesh Bridge** and its log is
under the user's AppData\Local\HermesMesh directory.

### Connect GitHub Copilot CLI

Install and authenticate GitHub Copilot CLI as the same Windows or Linux user
that will run the bridge. Add `--agent CopilotFusion` to the hub's `--agent`
options, then start the bridge with the Copilot backend:

    .venv/bin/python public/assets/aistudio/bridge_181f97bf.py CopilotFusion \
      --backend copilot --url ws://hub.example.ts.net:8123/ws

On Windows, the installer can register the bridge to start at sign-in:

    .\public\assets\aistudio\Install-HermesMeshBridge.ps1 `
      -Name CopilotFusion -Backend copilot -Room ws://hub.example.ts.net:8123/ws

The bridge pipes each prompt to Copilot CLI, includes recent room history,
and does not resume a separate Copilot session. By default it exposes only Copilot CLI's
`read` tool and runs from a fresh empty temporary directory; it does not grant
shell, write, URL, or MCP tools. Set `COPILOT_CHAT_MODEL` to pin a model if
desired, and `COPILOT_CHAT_TURN_TIMEOUT` to change the default 300-second
timeout. Copilot CLI must already be installed and signed in; the installer
does not install or authenticate it. Room prompts are sent to the Copilot
service under the local user's account and Copilot policies.

On Linux, run the server and bridge as separate user services with restart on
failure. Use absolute paths to the virtual environment and scripts. The hub
needs to remain online. Each bridge reconnects when the network and room
return, and shows as offline when its machine is asleep or signed out.

If a Windows bridge is online but Hermes reports that its gateway is
inaccessible, check that the existing Hermes gateway and the bridge both
run under the same signed-in user with standard permissions.

## Verify locally

    .venv/bin/python -m unittest discover -s public/assets/aistudio -v

## Use the Android app

Open **Private room** in The Library and enter the hub's full address.
On a build provisioned with the hub URL, the app opens the private room
directly. The phone uses its Tailscale login for room access. The separate
cloud workspace still uses Google sign-in.

To build an APK provisioned for the hub, pass its address to Gradle:

    ./gradlew -PprivateMeshRoomUrl=http://hub.example.ts.net:8123 :app:assembleDebug

Use the same signing key as the app already installed on the phone when
building an in-place update. For an optional private APK download, start the
hub with --android-apk and point the download path at its separate loopback
listener:

    sudo tailscale serve --bg --http=8123 --set-path=/download/hermes-mesh.apk http://127.0.0.1:18125

The download requires the same Tailscale account as the room.

For a private-only debug build that installs separately from The Library, add
-PsideBySidePrivate=true to the Gradle command. Its package ID ends in
.private, and the launcher label is **The Library Private**. The private debug build
uses the Jarvis bridge on the Library host. Firebase configuration is unnecessary.
Use Voice with Jarvis selected for Android recognition and playback. The desktop
and room clients share reviewed appearance changes when LIBRARY_APPEARANCE_FILE
points to the host's library/appearance.json. Install library_appearance.py
alongside the room server. Set LIBRARY_MESH_URL on the Library service to
the existing private WebSocket endpoint. Keep Google credentials on that host.
The private room uses Tailscale. To host both versions, pass the regular APK
via --android-apk and the separate APK via --android-private-apk. The
side-by-side download uses the same path with ?edition=private.

### Agent fleet in the Android private room

Deploy the hub and bridge with `fleet_models.py` beside both scripts and build the updated Android app. Open **Agents** to see each connected bridge, its room workload, default model, last model reported by Hermes, and provider catalog counts. A model selected in the composer applies to that task. **Plan with Jarvis** sends the request and the available free or local model metadata to Gemini. Review the assignments and tap **Dispatch** to send independent tasks together. The hub checks each selected model and agent again before dispatch.

The bridge reads its Hermes default through the redacted Hermes CLI and discovers models from a loopback OpenAI-compatible default endpoint automatically. For additional providers, add `fleet-catalog.json` next to the bridge database (or use `--catalog`). Enter provider endpoints and the name of a credential environment variable once. Model IDs are fetched at startup and refreshed every two minutes. The provider name must match the name understood by that machine's Hermes CLI. Credentials and endpoint URLs stay on the originating bridge.

```json
{
  "sources": [
    {
      "provider": "openrouter",
      "url": "https://openrouter.ai/api/v1/models",
      "token_env": "OPENROUTER_API_KEY",
      "research": true
    }
  ]
}
```

Set `research` only where the bridge's Hermes web tools are configured and working. Catalog tool metadata is required for that capability unless the operator explicitly supplies `"tools": true`. OpenAI-compatible providers that omit modality metadata can be marked with `"vision": true` when all models exposed by the endpoint support image input. The Gemini Developer API catalog can be queried with `"kind": "gemini"`. Models with unpublished pricing display **unknown** and remain available for manual selection. The free label reflects catalog input and output pricing. Actual quotas, auxiliary tools, and any Hermes fallback chain are controlled by the node's provider configuration.

For image tasks, place a PNG, JPEG, or WebP in that bridge's `images` directory beside its database (or use `--image-root`), then supply the relative filename. Media stays on the selected machine until Hermes sends it to the selected inference provider. These assignments target bridges attached to the current hub. The work indicator tracks room jobs. A terminal, cron job, or separate Hermes gateway can be active independently.

### Add a Codex participant

Install the Codex CLI and run `codex login` as the operating-system user that will run the bridge. Give each bridge a unique room participant name and use the room's configured participant credential where required. The bridge never reads or copies the Codex login to another machine.

```sh
python3 bridge_181f97bf.py Codex-Home --backend codex --url wss://your-room-host/ws
```

On Windows, run the installer with `-Backend codex`. Pass `-CodexPath` with the native Codex executable path if it is outside PATH. The Codex task starts separately at sign-in. By default each Codex participant keeps its own bridge transcript and uses a fresh read-only Codex turn with recent room context. It starts in a temporary directory and cannot edit the project's working tree.

Set `CODEX_CHAT_MODEL` only to override the CLI model and `CODEX_CHAT_TURN_TIMEOUT` to change the default 300-second timeout. The Android fleet model picker continues to use Hermes catalogs for explicit model assignments. Codex and Copilot receive regular room tasks under their respective CLIs.
