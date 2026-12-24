// server/static.ts — split out of the former monolithic server.ts (2026-12-23).
import path from "node:path";
import express, { type Request, type Response, type NextFunction } from "express";
import { app, store } from "./context.ts";
import { ROOT } from "./paths.ts";

// Optional token guard if LIBRARY_API_TOKEN is explicitly configured
app.use((req: Request, res: Response, next: NextFunction) => {
  const token = (process.env.LIBRARY_API_TOKEN || "").trim();
  if (token && req.path.startsWith("/api/") && req.path !== "/api/health") {
    if (req.header("x-library-token") !== token) {
      res.status(401).json({ error: "library token required" });
      return;
    }
  }
  next();
});

// Static frontend assets & pages
app.use("/desk", express.static(path.join(ROOT, "desk")));
app.use("/src/assets/images", express.static(path.join(ROOT, "src", "assets", "images")));
app.get("/vendor/d3.min.js", (_req, res) => {
  res.sendFile(path.join(ROOT, "node_modules", "d3", "dist", "d3.min.js"));
});
app.get("/vendor/firebase/firebase-app-compat.js", (_req, res) => {
  res.sendFile(path.join(ROOT, "node_modules", "firebase", "firebase-app-compat.js"));
});
app.get("/vendor/firebase/firebase-auth-compat.js", (_req, res) => {
  res.sendFile(path.join(ROOT, "node_modules", "firebase", "firebase-auth-compat.js"));
});

app.get("/", (_req, res) => {
  res.sendFile(path.join(ROOT, "desk", "reading-room.html"));
});
app.get("/reading-room", (_req, res) => {
  res.sendFile(path.join(ROOT, "desk", "reading-room.html"));
});

app.get("/api/health", (_req, res) => {
  res.json({
    status: "ok",
    entries: store.folios.size,
  });
});

