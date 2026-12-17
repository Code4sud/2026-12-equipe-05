/* Flux caméra de la sandbox.
   Mêmes routes que robot/robot_api.py (IMAGE_VIEWS) et même adresse par défaut
   que config/settings.py (SANDBOX_BASE_URL). Autre sandbox : ?sandbox=http://hote:port

   L'API renvoie une image PNG fixe par requête : on la redemande en boucle,
   une requête à la fois par caméra, au plus toutes les INTERVAL_MS.

   Profondeur (/image/top/depth) non affichée : PNG 16 bits en mm, illisible
   tel quel, et l'API n'envoie pas d'en-tête CORS, donc pas de lecture des
   octets depuis la page. Il faudra passer par le backend (proxy). */

(() => {
  const DEFAULT_SANDBOX = "http://paiper-sandox.tail21cccc.ts.net:3012";
  const params = new URLSearchParams(location.search);
  const BASE = (params.get("sandbox") || DEFAULT_SANDBOX).replace(/\/$/, "");
  const INTERVAL_MS = Number(params.get("cam_ms")) || 500;
  const FAILS_BEFORE_ERROR = 3;

  const ROUTES = {
    top_rgb: "/image/top/rgb",
    top_depth: "/image/top/depth",
    gripper_rgb: "/image/gripper/rgb",
  };

  const ui = window.AgentUI;
  const fpsEl = document.getElementById("cam-fps");

  let live = true;
  let fails = 0;
  let frames = 0;

  const feeds = [
    { cam: "top", route: () => ROUTES.top_rgb, timer: null },
    { cam: "gripper", route: () => ROUTES.gripper_rgb, timer: null },
  ];

  function markConnection(ok) {
    if (ok) {
      fails = 0;
      ui.setConnection("sandbox", "ok");
      ui.setSystem({ api: "connected" });
    } else if (++fails >= FAILS_BEFORE_ERROR) {
      ui.setConnection("sandbox", "error");
      ui.setSystem({ api: "disconnected" });
    }
    document.querySelectorAll(".camera").forEach((f) => f.classList.toggle("is-stale", !ok && fails >= FAILS_BEFORE_ERROR));
  }

  function tick(feed) {
    clearTimeout(feed.timer);
    if (!live) return;
    const started = performance.now();
    const next = () => {
      const wait = Math.max(0, INTERVAL_MS - (performance.now() - started));
      feed.timer = setTimeout(() => tick(feed), wait);
    };
    ui.setCamera(feed.cam, `${BASE}${feed.route()}?t=${Date.now()}`, {
      onload: () => { frames++; markConnection(true); next(); },
      onerror: () => { markConnection(false); feed.timer = setTimeout(() => tick(feed), INTERVAL_MS * 4); },
    });
  }

  function start() { live = true; feeds.forEach(tick); }
  function stop() { live = false; feeds.forEach((f) => clearTimeout(f.timer)); }

  // Images par seconde, toutes caméras confondues
  setInterval(() => {
    fpsEl.textContent = live ? `${frames.toFixed(0)} img/s` : "en pause";
    frames = 0;
  }, 1000);

  document.getElementById("live-toggle").addEventListener("change", (e) => (e.target.checked ? start() : stop()));

  window.AgentCameras = { BASE, ROUTES, start, stop };
  start();
})();
