import { state } from "../state.js";
import { $, escapeHtml, describeObject, describePlatform } from "../utils.js";
import { setSystem } from "./system.js";

const COLORS = { red: "#ef4444", blue: "#3b82f6", yellow: "#eab308" };
const UNKNOWN_COLOR = "#8a9a93";

// Taille de l'image du dessus, repère des Pixel(u, v).
// Mise à jour dès que le vrai flux caméra est chargé.
const topImage = { width: 1280, height: 720 };

export function resetScene() {
  state.scene = null;
  renderOverlay();
  renderSceneList();
}

// "0.21, 0.08" ou "non calibré"
function formatPosition(position) {
  if (!position) return "non calibré";
  return `${position.x.toFixed(2)}, ${position.y.toFixed(2)}`;
}

// Un cadre de détection positionné en % de l'image du dessus.
function detectionBox(item, sizePercent, kind) {
  if (!item.pixel) return "";

  const left = (item.pixel.u / topImage.width) * 100;
  const top = (item.pixel.v / topImage.height) * 100;
  const color = detectionColor(item.color);
  const isPlatform = kind === "platform";
  const label = isPlatform ? item.id.replace("platform_", "plateau ") : item.id;

  const style = [
    `left: ${left}%`,
    `top: ${top}%`,
    `width: ${sizePercent}%`,
    "aspect-ratio: 1",
    `color: ${color}`,
  ].join("; ");

  return `
    <div class="det det-${kind}" style="${style}">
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
    .map((platform) => detectionBox(platform, 15, "platform"));

  const objectBoxes = state.scene.objects
    .map((object) => detectionBox(object, object.size === "large" ? 7 : 5, "object"));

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
      renderOverlay();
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
