import { state } from "../state.js";
import { $, escapeHtml, COLOR_FR, describeObject, describePlatform } from "../utils.js";
import { setSystem } from "./system.js";

const COLORS = { red: "#ef4444", blue: "#3b82f6", yellow: "#eab308" };
const UNKNOWN_COLOR = "#8a9a93";

// Taille de l'image du dessus, repère des Pixel(u, v).
// Mise à jour dès que le vrai flux caméra est chargé.
const topImage = { width: 1280, height: 720 };

let simulated = false;
let highlightedId = null;

export function resetScene() {
  setSimulation(null);
  state.scene = null;
  highlightedId = null;
  renderOverlay();
  renderSceneList();
}

export function stopSimulation() {
  if (!simulated) return;
  $(".camera-overlay .is-target")?.getAnimations().forEach((animation) => animation.pause());
  setSimulation("Arrêt d’urgence");
}

// "0.21, 0.08" ou "non calibré"
function formatPosition(position) {
  if (!position) return "non calibré";
  return `${position.x.toFixed(2)}, ${position.y.toFixed(2)}`;
}

export function previewChoice(objectId) {
  document.querySelectorAll(".det-object").forEach((box) => {
    const object = state.scene?.objects[Number(box.dataset.objectIndex)];
    box.classList.toggle("is-preview", Boolean(objectId) && object?.id === objectId);
  });
}

// Un cadre de détection positionné en % de l'image du dessus.
const simulationImage = { width: 1280, height: 720 };

export function setSimulation(caption) {
  simulated = Boolean(caption);
  $(".panel-vision").classList.toggle("is-simulation", simulated);
  $("#simulation-caption").textContent = caption || "";
}

export function moveHighlight(pixel, duration) {
  const box = $(".camera-overlay .is-target");
  if (!box) return;
  box.style.transition = `left ${duration}ms ease-in-out, top ${duration}ms ease-in-out`;
  box.style.left = `${(pixel.u / simulationImage.width) * 100}%`;
  box.style.top = `${(pixel.v / simulationImage.height) * 100}%`;
}

function detectionBox(item, sizePercent, kind, index) {
  if (!item.pixel) return "";

  const image = simulated ? simulationImage : topImage;
  const left = (item.pixel.u / image.width) * 100;
  const top = (item.pixel.v / image.height) * 100;
  const color = detectionColor(item.color);
  const isPlatform = kind === "platform";
  let label = isPlatform ? item.id.replace("platform_", "plateau ") : item.id;
  if (simulated) label = isPlatform ? describePlatform(item.id) : `cube ${COLOR_FR[item.color]}`;

  const classes = ["det", `det-${kind}`];
  if (item.id === highlightedId) classes.push("is-target");

  const style = [
    `left: ${left}%`,
    `top: ${top}%`,
    `width: ${sizePercent}%`,
    "aspect-ratio: 1",
    `color: ${color}`,
  ].join("; ");

  return `
    <div class="${classes.join(" ")}" data-object-index="${index}" style="${style}">
      <span><b>${escapeHtml(label)}</b></span>
    </div>`;
}

function renderOverlay() {
  const overlay = $('.camera[data-cam="top"] .camera-overlay');
  if (!state.scene) {
    overlay.innerHTML = "";
    return;
  }

  const platformBoxes = state.scene.platforms
    .map((platform, index) => detectionBox(platform, 15, "platform", index));

  const objectBoxes = state.scene.objects
    .map((object, index) => detectionBox(object, object.size === "large" ? 7 : 5, "object", index));

  overlay.innerHTML = [...platformBoxes, ...objectBoxes].join("");
}

function detectionColor(color) {
  return Object.hasOwn(COLORS, color) ? COLORS[color] : UNKNOWN_COLOR;
}

function sceneObjectRow(object) {
  const color = detectionColor(object.color);
  const shape = object.type === "ball" ? "border-radius: 50%;" : "";

  return `
    <li>
      <span class="swatch" style="background: ${color}; ${shape}"></span>
      ${escapeHtml(describeObject(object.id))}
      <span class="meta">${formatPosition(object.position)}</span>
    </li>`;
}

function scenePlatformRow(platform) {
  const color = detectionColor(platform.color);

  return `
    <li>
      <span class="swatch" style="outline: 1px dashed ${color}; background: transparent;"></span>
      ${escapeHtml(describePlatform(platform.id))}
      <span class="meta">${formatPosition(platform.position)}</span>
    </li>`;
}

function renderSceneList() {
  const list = $("#scene-list");
  const meta = $("#scene-meta");
  if (!state.scene) {
    list.innerHTML = `<li class="empty">Aucune scène perçue.</li>`;
    meta.textContent = "";
    return;
  }

  const { objects, platforms } = state.scene;
  list.innerHTML = [...objects.map(sceneObjectRow), ...platforms.map(scenePlatformRow)].join("");
  meta.textContent = `${objects.length} objet(s) · ${platforms.length} plateau(x)`;
}

export function setScene(scene) {
  state.scene = scene;
  renderOverlay();
  renderSceneList();
  setSystem({ vision: scene ? "ready" : "unknown" });
}

// Met un objet en évidence sur l'image (celui que le robot manipule).
export function highlight(id) {
  highlightedId = id;
  renderOverlay();
}

/* =========================================================================
   Caméras
   ========================================================================= */

// Affiche une image dans une vue caméra (URL ou data URL) ; null = pas de flux.
// L'image est chargée hors écran puis échangée, pour éviter le clignotement.
export function setCamera(cam, src, { onload, onerror } = {}) {
  const figure = $(`.camera[data-cam="${cam}"]`);
  if (!figure || cam === "depth") return;

  const img = figure.querySelector("img");
  const placeholder = figure.querySelector(".camera-empty");

  if (!src) {
    img.hidden = true;
    placeholder.hidden = false;
    return;
  }

  const nextFrame = new Image();

  nextFrame.onload = () => {
    const { naturalWidth: width, naturalHeight: height } = nextFrame;

    img.src = nextFrame.src;
    img.hidden = false;
    placeholder.hidden = true;

    // Le cadre et les détections suivent les proportions du flux.
    figure.style.setProperty("--ar", width / height);


    // Les détections sont en pixels : on recale si la taille réelle diffère.
    const sizeChanged = width !== topImage.width || height !== topImage.height;
    if (cam === "top" && sizeChanged) {
      topImage.width = width;
      topImage.height = height;
      if (!simulated) renderOverlay();
    }

    if (onload) onload(nextFrame);
  };

  nextFrame.onerror = () => {
    if (onerror) onerror();
  };

  nextFrame.src = src;
}

$("#overlay-toggle").addEventListener("change", (event) => {
  $('.camera[data-cam="top"] .camera-overlay').hidden = !event.target.checked;
});
