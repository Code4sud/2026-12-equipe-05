/* Flux caméra de la sandbox.
   Mêmes routes que robot/robot_api.py (IMAGE_VIEWS).
   Adresse via ?sandbox=http://hote:port ou window.SANDBOX_API_URL avant ce module.

   L'API renvoie une image PNG fixe par requête : on la redemande en boucle,
   une requête à la fois par caméra, au plus toutes les INTERVAL_MS.

   Profondeur : PNG 16 bits en mm, sans en-tête CORS côté sandbox. Le
   backend agent (agent/ui_server.py) le relaie avec CORS sur /ui/depth,
   à l'adresse de ?agent= ou window.AGENT_API_URL, puis png16.js décode
   les millimètres pour AgentUI.setDepth. */

import { lireBaseAgent } from "./backend.js";
import { decodeDepthPng } from "./png16.js";

(() => {
  const params = new URLSearchParams(location.search);
  const cleanUrl = (value) => (value || "").trim().replace(/\/$/, "");
  const BASE = cleanUrl(params.get("sandbox") || window.SANDBOX_API_URL);
  const DEPTH_BASE = lireBaseAgent(location.search, window.AGENT_API_URL);
  const INTERVAL_MS = Number(params.get("cam_ms")) || 500;
  const FAILS_BEFORE_ERROR = 3;

  const ROUTES = {
    top_rgb: "/image/top/rgb",
    top_depth: "/ui/depth", // sur le backend agent, pas sur la sandbox
    gripper_rgb: "/image/gripper/rgb",
  };

  const ui = window.AgentUI;
  const fpsLabel = document.getElementById("cam-fps");

  let live = false;

  let frameCount = 0;

  // Image classique : la balise <img> suffit, pas besoin de CORS.
  function loadImage(feed, url) {
    return new Promise((resolve, reject) => {
      ui.setCamera(feed.cam, url, { onload: resolve, onerror: reject });
    });
  }

  // Profondeur : octets du PNG lus via le backend, puis décodés en millimètres.
  async function loadDepth(feed, url, isCurrent) {
    const response = await fetch(url, { cache: "no-store" });
    if (!response.ok) throw new Error(`profondeur via le backend : HTTP ${response.status}`);
    const frame = await decodeDepthPng(await response.arrayBuffer());
    if (isCurrent()) ui.setDepth(frame);
  }

  const feeds = [];
  if (BASE) {
    feeds.push(
      { cam: "top", base: BASE, route: ROUTES.top_rgb, load: loadImage },
      { cam: "gripper", base: BASE, route: ROUTES.gripper_rgb, load: loadImage },
    );
  }
  if (DEPTH_BASE) {
    feeds.push({ cam: "depth", base: DEPTH_BASE, route: ROUTES.top_depth, load: loadDepth });
  } else {
    document.querySelector('[data-cam="depth"] .camera-empty').textContent = "Backend agent non branché";
  }
  // run : numéro de boucle. Une image arrivée après stop/start est ignorée.
  feeds.forEach((feed) => Object.assign(feed, { timer: null, failures: 0, run: 0 }));

  function setStatus(feed, status) {
    const figure = document.querySelector(`[data-cam="${feed.cam}"]`);
    figure.dataset.status = status;
    figure.classList.toggle("is-stale", status === "error");
    figure.querySelector("figcaption").title = {
      ok: "Connectée", error: "Déconnectée", paused: "En pause", waiting: "Connexion…",
    }[status];
  }

  function markConnection(feed, ok) {
    feed.failures = ok ? 0 : feed.failures + 1;
    if (ok) {
      setStatus(feed, "ok");
      ui.setConnection("sandbox", "ok");
    } else if (feed.failures >= FAILS_BEFORE_ERROR) {
      setStatus(feed, "error");
      if (feeds.every((item) => item.failures >= FAILS_BEFORE_ERROR)) {
        ui.setConnection("sandbox", "error");
      }
    }
  }

  const panel = document.querySelector(".panel-vision");
  panel.querySelectorAll(".camera button").forEach((button) => {
    button.addEventListener("click", () => {
      panel.querySelector(".camera-main").classList.remove("camera-main");
      button.closest(".camera").classList.add("camera-main");
    });
  });

  const fullscreen = document.getElementById("vision-fullscreen");
  fullscreen.hidden = !document.fullscreenEnabled;
  fullscreen.addEventListener("click", async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await panel.requestFullscreen();
    } catch (error) {
      console.warn("Plein écran indisponible", error);
    }
  });
  document.addEventListener("fullscreenchange", () => {
    fullscreen.title = document.fullscreenElement ? "Quitter le plein écran" : "Plein écran";
    fullscreen.setAttribute("aria-label", fullscreen.title);
  });

  // Demande une image, puis programme la suivante.
  async function requestFrame(feed, run) {
    clearTimeout(feed.timer);
    const isCurrent = () => live && feed.run === run;
    if (!isCurrent()) return;

    const startedAt = performance.now();
    const url = `${feed.base}${feed.route}?t=${Date.now()}`; // ?t= évite le cache

    let ok = true;
    try {
      await feed.load(feed, url, isCurrent);
    } catch (error) {
      ok = false;
      if (!feed.failures && error) console.warn(`Caméra ${feed.cam} :`, error.message || error);
    }
    if (!isCurrent()) return;

    if (ok) frameCount += 1;
    markConnection(feed, ok);
    const delayMs = ok
      ? Math.max(0, INTERVAL_MS - (performance.now() - startedAt))
      : INTERVAL_MS * 4; // on espace les essais si ça échoue
    feed.timer = setTimeout(() => requestFrame(feed, run), delayMs);
  }

  function start() {
    if (!feeds.length) return;
    live = true;
    feeds.forEach((feed) => {
      feed.run += 1;
      setStatus(feed, "waiting");
      requestFrame(feed, feed.run);
    });
  }

  function stop() {
    live = false;
    feeds.forEach((feed) => {
      feed.run += 1;
      clearTimeout(feed.timer);
      setStatus(feed, "paused");
    });
  }

  window.AgentCameras = { BASE, DEPTH_BASE, ROUTES, start, stop };
  const liveToggle = document.getElementById("live-toggle");
  if (!feeds.length) {
    liveToggle.checked = false;
    liveToggle.disabled = true;
    fpsLabel.textContent = "Sandbox non configurée";
    return;
  }

  // Compteur d'images par seconde, toutes caméras confondues.
  setInterval(() => {
    fpsLabel.textContent = live ? `${frameCount} img/s` : "en pause";
    frameCount = 0;
  }, 1000);

  liveToggle.addEventListener("change", (event) => {
    if (event.target.checked) start();
    else stop();
  });

  // Une image en cours de chargement retarde l'événement load de la page.
  // Lancé trop tôt, le flux en a toujours une en vol : load ne se déclenche
  // jamais et l'onglet tourne en chargement sans fin. On attend donc load.
  function startWhenLoaded() {
    if (liveToggle.checked) start();
  }

  if (document.readyState === "complete") startWhenLoaded();
  else window.addEventListener("load", startWhenLoaded, { once: true });
})();
