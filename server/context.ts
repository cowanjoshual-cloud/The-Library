// server/context.ts — split out of the former monolithic server.ts (2026-12-23).
import express, { type Request, type Response, type NextFunction } from "express";
import { LibraryStore, type ChatMessageRecord, type FolioStep, type LetterRecord } from "../src/libraryStore.ts";
import { JarvisSmartRouter } from "../src/smartRouter.ts";
import { TieredMemorySystem } from "../src/tieredMemory.ts";
import { AtomicAdventureEngine } from "../src/atomicAdventureEngine.ts";
import { MultiStreamAtomicEngine } from "../src/multiStreamEngine.ts";
import { BlueGreenManager } from "../src/blueGreenManager.ts";
import { ROOT } from "./paths.ts";


export const store = new LibraryStore(ROOT);
export const smartRouter = new JarvisSmartRouter();
if (Array.isArray(store.enabledRouterModels)) {
  const allow = new Set(store.enabledRouterModels);
  for (const slot of smartRouter.slots) {
    slot.enabled = allow.has(slot.id);
  }
}
// Shared difficulty keywords live in config/routing_rules.json ("difficulty"),
// the same file the Python routing lane reads; wire them into the router.
smartRouter.setDifficultyConfig(store.routerDifficulty);
export const tieredMemory = new TieredMemorySystem(store, ROOT);
tieredMemory.startBackgroundConsolidation(30000);
export const blueGreen = new BlueGreenManager(store, tieredMemory, ROOT);
export const atomicEngine = new AtomicAdventureEngine(store, smartRouter, tieredMemory, blueGreen);
export const multiStreamEngine = new MultiStreamAtomicEngine(store, tieredMemory, atomicEngine, ROOT);
export const app = express();
app.use(express.json({ limit: "2mb" }));
