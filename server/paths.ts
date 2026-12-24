// server/paths.ts — split out of the former monolithic server.ts (2026-12-23).
import path from "node:path";
import { fileURLToPath } from "node:url";

export const __filename = fileURLToPath(import.meta.url);
export const __dirname = path.dirname(__filename);
// repo root: this module lives in server/, so step up one level
export const ROOT = path.resolve(__dirname, "..");
export const rawPort = process.env.PORT;
export const nginxPort = process.env.NGINX_PORT;
export const defaultPort = Number(process.env.DEFAULT_APP_PORT || 3000);
export const parsedRawPort = Number(rawPort && (!nginxPort || rawPort !== nginxPort) ? rawPort : defaultPort);
export const PORT = Number.isFinite(parsedRawPort) && parsedRawPort > 0 ? parsedRawPort : 3000;
export const HOST = "0.0.0.0";
