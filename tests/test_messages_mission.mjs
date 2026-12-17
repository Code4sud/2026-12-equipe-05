// Exécution hors ligne avec node --test tests/test_messages_mission.mjs
import assert from "node:assert/strict";
import test from "node:test";
import { creerBackend } from "../interface/backend.js";

test("les messages précèdent la question, sans doublon à la relecture", async (t) => {
  const chat = [];
  const ui = new Proxy({
    addMessage: (_, texte) => chat.push(texte),
    awaitClarification: (texte) => chat.push(texte),
  }, { get: (objet, cle) => objet[cle] ?? (() => {}) });
  const etat = {
    mission: { id: "a" }, next: 1, journal: [{ index: 0, name: "ask_clarification" }],
    result: { status: "clarification_needed", clarification_question: "Lequel ?" },
    messages: [{ index: 0, text: "Observation" }, { index: 1, text: "Objectif" }], messages_next: 2,
  };
  const backend = creerBackend("hors-ligne", ui);
  t.mock.method(globalThis, "fetch", async () => ({ ok: true, json: async () => etat }));
  let lire;
  t.mock.method(globalThis, "setTimeout", (fn) => { lire = fn; });
  backend.start();
  await new Promise(setImmediate);
  await lire();
  assert.deepEqual(chat, ["Observation", "Objectif", "Lequel ?"]);
  Object.assign(etat, {
    mission: { id: "b" }, journal: [], result: null,
    messages: [{ index: 2, text: "Reprise" }], messages_next: 3,
  });
  await lire();
  await lire();
  backend.stop();
  assert.deepEqual(chat, ["Observation", "Objectif", "Lequel ?", "Reprise"]);
});

test("les phases suivent l'ordre réel : observer, comprendre, planifier", async (t) => {
  const appels = [];
  const ui = new Proxy({
    setPhase: (phase) => appels.push(phase),
    setActiveAction: (...args) => appels.push(`action:${args.join(",")}`),
  }, { get: (objet, cle) => objet[cle] ?? (() => {}) });
  const etat = { mission: { id: "m", running: true, journal_start: 0 }, next: 0, journal: [] };
  const backend = creerBackend("hors-ligne", ui);
  t.mock.method(globalThis, "fetch", async () => ({ ok: true, json: async () => etat }));
  let lire;
  t.mock.method(globalThis, "setTimeout", (fn) => { lire = fn; });
  backend.start();
  await new Promise(setImmediate);
  const ajouter = async (...lignes) => {
    etat.journal = lignes.map((ligne, i) => ({ index: etat.next + i, ...ligne }));
    etat.next += lignes.length;
    await lire();
  };

  await ajouter();
  await ajouter({ name: "observe_scene" });
  await ajouter({ name: "appel_llm", arguments: { fournisseur: "oreus" }, error: "sans JSON" });
  assert.deepEqual(appels, ["perceive", "understand"]);
  await ajouter({ name: "appel_llm", arguments: { fournisseur: "gemini" } });
  await ajouter({ name: "robot_step", arguments: { action: 0, step: "approach", phase: "pick", target: "x" } });
  await ajouter({ name: "verify_result", error: "cube absent" });
  // Reprise : nouvelle observation (sans retour en arrière), puis exécution.
  await ajouter({ name: "observe_scene" });
  await ajouter({ name: "robot_step", arguments: { action: 0, step: "lower", phase: "place", target: "x" } });
  etat.result = { status: "success" };
  await ajouter({ name: "verify_result", result: { status: "success" } });
  backend.stop();
  assert.deepEqual(appels, [
    "perceive", "understand", "plan", "execute", "action:0,approach,pick", "verify",
    "execute", "action:0,lower,place", "verify", "done",
  ]);
});
