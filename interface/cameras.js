/* Flux caméra de la sandbox.
   Mêmes routes que robot/robot_api.py (IMAGE_VIEWS).
   Adresse via ?sandbox=http://hote:port ou window.SANDBOX_API_URL avant ce module.

   L'API renvoie une image PNG fixe par requête : on la redemande en boucle,
   une requête à la fois par caméra, au plus toutes les INTERVAL_MS.

   Profondeur (/image/top/depth) non affichée : PNG 16 bits en mm, illisible
   tel quel, et l'API n'envoie pas d'en-tête CORS, donc pas de lecture des
   octets depuis la page. Il faudra passer par le backend (proxy). */

(() => {
  const params = new URLSearchParams(location.search);
  const BASE = (params.get("sandbox") || window.SANDBOX_API_URL || "").trim().replace(/\/$/, "");
  const INTERVAL_MS = Number(params.get("cam_ms")) || 500;
  const FAILS_BEFORE_ERROR = 3;

  const ROUTES = {
    top_rgb: "/image/top/rgb",
    top_depth: "/image/top/depth",
    gripper_rgb: "/image/gripper/rgb",
  };

  const ui = window.AgentUI;
  const fpsLabel = document.getElementById("cam-fps");

  let live = false;

  let frameCount = 0;

  const feeds = [
    { cam: "top", route: ROUTES.top_rgb, timer: null, failures: 0 },
    { cam: "gripper", route: ROUTES.gripper_rgb, timer: null, failures: 0 },
  ];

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
  function requestFrame(feed) {
    clearTimeout(feed.timer);
    if (!live) return;

    const startedAt = performance.now();
    const url = `${BASE}${feed.route}?t=${Date.now()}`; // ?t= évite le cache

    function scheduleNext(delayMs) {
      feed.timer = setTimeout(() => requestFrame(feed), delayMs);
    }

    ui.setCamera(feed.cam, url, {
      onload: () => {
        if (!live) return;
        frameCount += 1;
        markConnection(feed, true);
        const elapsed = performance.now() - startedAt;
        scheduleNext(Math.max(0, INTERVAL_MS - elapsed));
      },
      onerror: () => {
        if (!live) return;
        markConnection(feed, false);
        scheduleNext(INTERVAL_MS * 4); // on espace les essais si ça échoue
      },
    });
  }

  function start() {
    if (!BASE) return;
    live = true;
    feeds.forEach((feed) => {
      setStatus(feed, "waiting");
      requestFrame(feed);
    });
  }

  function stop() {
    live = false;
    feeds.forEach((feed) => {
      clearTimeout(feed.timer);
      setStatus(feed, "paused");
    });
  }

  window.AgentCameras = { BASE, ROUTES, start, stop };
  const liveToggle = document.getElementById("live-toggle");
  if (!BASE) {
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
