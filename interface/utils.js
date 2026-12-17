import { findObject, findPlatform } from "./state.js";

export const $ = (selector) => document.querySelector(selector);

export const COLOR_FR = { red: "rouge", blue: "bleu", yellow: "jaune" };
const SIZE_FR = { small: "petit", large: "grand" };

export const STEP_FR = {
  approach: "approche",
  open: "ouverture pince",
  lower: "descente",
  close: "fermeture pince",
  lift: "levée",
  retract: "repli",
  home: "retour au repos",
  move_joints: "mouvement des articulations",
  approach_object: "approche",
  open_gripper: "ouverture pince",
  grasp_object: "saisie",
  lift_object: "levée",
  move_to_destination: "transfert",
  lower_object: "descente",
  release_object: "dépôt",
  verify_result: "contrôle",
  clear_view: "vue dégagée",
};

export function currentTime() {
  return new Date().toLocaleTimeString("fr-FR", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

// Échappe le texte avant de l'insérer dans du HTML.
export function escapeHtml(value) {
  const replacements = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" };
  return String(value).replace(/[&<>"]/g, (char) => replacements[char]);
}

export function scrollToBottom(element) {
  element.scrollTop = element.scrollHeight;
}

// "cube petit bleu", "balle petit jaune"…
export function describeObject(id) {
  const object = findObject(id);
  if (!object) return id;

  const words = [
    object.type === "ball" ? "balle" : "cube",
    SIZE_FR[object.size],
    COLOR_FR[object.color],
  ];
  return words.filter(Boolean).join(" ");
}

// "plateau rouge"
export function describePlatform(id) {
  const platform = findPlatform(id);
  return platform ? `plateau ${COLOR_FR[platform.color]}` : id;
}

// "Déplacer cube petit bleu → plateau bleu"
export function actionLabel(objectId, destinationId) {
  const verb = destinationId ? "Déplacer" : "Saisir";
  const label = `${verb} ${describeObject(objectId)}`;
  return destinationId ? `${label} → ${describePlatform(destinationId)}` : label;
}
