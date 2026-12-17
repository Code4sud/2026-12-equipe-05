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
