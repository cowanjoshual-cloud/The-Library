// server/ws.ts — WebSocket layer split out of the former monolithic server.ts.
// Multiplexed on the same port: /api/concierge/talk and /api/concierge/listen.
import type { Server } from "node:http";
import { WebSocketServer, WebSocket } from "ws";
import { isPlainObject, errorMessage, safeJsonStringify } from "./util.ts";
import { handleJarvisRequest } from "./agent.ts";

export function wsSendJson(ws: WebSocket, payload: unknown): void {
  if (ws.readyState !== WebSocket.OPEN) return;
  try {
    ws.send(safeJsonStringify(payload));
  } catch {
    // ignore closed/broken socket
  }
}

export function registerWebSocket(server: Server): void {
  // WebSockets multiplexed on port 3000
  const wss = new WebSocketServer({ noServer: true });

  server.on("upgrade", (req, socket, head) => {
    const pathname = (req.url || "").split("?")[0];
    if (pathname === "/api/concierge/talk" || pathname === "/api/concierge/listen") {
      wss.handleUpgrade(req, socket, head, (ws) => {
        wss.emit("connection", ws, req);
      });
    } else {
      socket.destroy();
    }
  });

  wss.on("connection", (ws: WebSocket, req) => {
    ws.on("error", () => {
      // ignore dropped client socket errors
    });
    const pathname = (req.url || "").split("?")[0];
    if (pathname === "/api/concierge/talk") {
      ws.on("message", async (raw) => {
        try {
          let parsed: unknown;
          try {
            parsed = JSON.parse(raw.toString("utf-8"));
          } catch {
            wsSendJson(ws, { error: "Invalid JSON message" });
            return;
          }
          if (!isPlainObject(parsed)) {
            wsSendJson(ws, { error: "Expected JSON object message" });
            return;
          }
          const result = await handleJarvisRequest({ input: parsed.input, work: parsed.work });
          wsSendJson(ws, result);
        } catch (err) {
          wsSendJson(ws, { error: errorMessage(err, "Voice request failed") });
        } finally {
          if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
            ws.close();
          }
        }
      });
      return;
    }

    if (pathname === "/api/concierge/listen") {
      wsSendJson(ws, { error: "Local Vosk speech recognition is unavailable in this web container." });
      if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
        ws.close();
      }
    }
  });
}
