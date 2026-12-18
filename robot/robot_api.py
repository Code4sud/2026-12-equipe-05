"""Client Python de la sandbox iQANTO (bras SO-101F).

Encapsule l'API REST IQ.Robotics.Sandbox 0.1.0 :
état, images, mouvements, kinématique, scénarios.

Règles tenues par ce module :
- toute cible hors bornes est refusée localement, avant l'appel HTTP ;
- aucune commande n'est envoyée si le robot n'est pas connecté ;
- un appel de mouvement attend le retour à l'immobilité, et lève
  MotionFailedError (avec ``error_message``) si MoveIt a échoué.
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, Optional

import requests

from config.settings import (
    BASE_URL,
    GRIPPER_LIMIT,
    GRIPPER_MIN_TRAVEL,
    GRIPPER_OPEN_TOLERANCE,
    GRIPPER_DEPART_TIMEOUT,
    GRIPPER_START_TIMEOUT,
    GRIPPER_STEADY_DEG,
    GRIPPER_STEADY_READS,
    GRIPPER_TOLERANCE,
    HTTP_TIMEOUT,
    IDLE_TIMEOUT,
    JOINT_SETTLE_DEG,
    READY_TIMEOUT,
    SETTLE_TIMEOUT,
    WAIT_MODE,
    JOINT_LIMITS,
    POSE_LIMITS,
    POLL_INTERVAL,
    SCENARIO_IDS,
)

# Vues caméra exposées par l'API, et leur chemin.
IMAGE_VIEWS = {
    "top_rgb": "/image/top/rgb",
    "top_depth": "/image/top/depth",
    "gripper_rgb": "/image/gripper/rgb",
}

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class SandboxError(RuntimeError):
    """Erreur de communication ou de réponse de la sandbox.

    ``status_code`` porte le code HTTP quand la sandbox a répondu, sinon None.
    """

    def __init__(self, message: str, status_code: Optional[int] = None):
        self.status_code = status_code
        super().__init__(message)


class SandboxRestartedError(SandboxError):
    """La simulation a redémarré pendant la mission : la scène n'est plus la même."""


class NotReadyError(SandboxError):
    """Le robot n'est pas prêt (déconnecté ou en mouvement)."""


class MotionFailedError(SandboxError):
    """MoveIt a échoué sur un mouvement.

    Porte le ``status`` et l'``error_message`` remontés par la sandbox :
    l'appelant doit s'arrêter là plutôt qu'enchaîner la commande suivante.
    """

    def __init__(self, status: str, error_message: str, error_code: Optional[int] = None):
        self.status = status
        self.error_message = error_message
        self.error_code = error_code
        super().__init__(f"{status}: {error_message}" if error_message else status)


def _cut(exc: SandboxError) -> bool:
    """Connexion refusée ou fermée. Un délai dépassé n'en est pas une : l'ordre court encore."""
    cause = exc.__cause__
    return isinstance(cause, requests.ConnectionError) and not isinstance(cause, requests.Timeout)


def _check_joint_limits(targets: Dict[str, float]) -> None:
    """Refuse localement tout angle hors bornes (degrés, URDF)."""
    unknown = set(targets) - set(JOINT_LIMITS)
    if unknown:
        raise ValueError(f"articulation(s) inconnue(s) : {sorted(unknown)}")
    for name, value in targets.items():
        low, high = JOINT_LIMITS[name]
        if not low <= value <= high:
            raise ValueError(
                f"{name}={value} degrés hors limites [{low}, {high}]"
            )


class SandboxClient:
    """Client HTTP de la sandbox. Un seul client par session suffit.

    ``reconnect_timeout`` : durée pendant laquelle une coupure est attendue,
    puis la requête refaite. 0 (défaut) : l'erreur remonte tout de suite.
    """

    reconnect_timeout = 0.0
    _sim_time: Optional[float] = None

    def __init__(
        self,
        base_url: Optional[str] = None,
        http_timeout: Optional[float] = None,
        idle_timeout: Optional[float] = None,
        poll_interval: Optional[float] = None,
    ):
        self.base_url = (base_url or BASE_URL).rstrip("/")
        self.http_timeout = http_timeout if http_timeout is not None else HTTP_TIMEOUT
        self.idle_timeout = idle_timeout if idle_timeout is not None else IDLE_TIMEOUT
        self.poll_interval = poll_interval if poll_interval is not None else POLL_INTERVAL
        self.session = requests.Session()

    # --- transport --------------------------------------------------------

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def _request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        """Requête HTTP. Une lecture, ou un ordre de mouvement, survit à une coupure.

        Les ordres visent une position absolue : les renvoyer une fois le bras
        immobile mène au même endroit.
        """
        move = method == "POST" and path.startswith("/move/") and path != "/move/stop"
        for attempt in range(3):
            try:
                return self._send(method, path, **kwargs)
            except SandboxError as exc:
                retry = self.reconnect_timeout > 0 and attempt < 2 and (
                    _cut(exc) and (move or method == "GET")
                    or exc.status_code == 500 and method == "GET"
                )
                if not retry:
                    if attempt and (_cut(exc) or exc.status_code == 500):  # revenue, puis retombée
                        self.reconnect_timeout = 0.0
                    raise
                self._reconnect(exc, still=move)
        raise AssertionError("inatteignable")

    def _before_retry(self) -> None:
        """Point de contrôle entre deux essais (arrêt d'urgence, démo prioritaire)."""

    def _reconnect(self, cause: SandboxError, still: bool) -> None:
        """Attend le retour de la sandbox, bras immobile si ``still``.

        Horloge repartie en arrière : elle a redémarré, continuer serait aveugle.
        """
        deadline = time.monotonic() + self.reconnect_timeout
        before, previous = self._sim_time, None
        while True:
            self._before_retry()
            if time.monotonic() >= deadline:
                # Panne durable : ne pas attendre de nouveau à chaque ordre suivant
                # (constaté le 18 décembre, mission bloquée plus de 13 minutes).
                self.reconnect_timeout = 0.0
                raise cause
            time.sleep(self.poll_interval)
            try:
                state = self._send("GET", "/state/robot").json()["so101f"]
                now = float(state["joints"]["timestamp"])
                joints = state["joints"]["data"]
                moving = state["move"]["data"]["manipulator_executing"]
            except (SandboxError, KeyError, TypeError, ValueError):
                previous = None
                continue
            if before is not None and now < before:
                raise SandboxRestartedError(
                    "la sandbox a redémarré pendant la mission : recharger le scénario") from cause
            if not still:
                return
            if not moving and previous is not None and all(
                    abs(joints[name] - previous.get(name, math.inf)) <= GRIPPER_STEADY_DEG for name in joints):
                return
            previous = dict(joints)

    def _send(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        try:
            response = self.session.request(
                method, self._url(path), timeout=self.http_timeout, **kwargs
            )
        except requests.RequestException as exc:
            raise SandboxError(f"sandbox injoignable ({self.base_url}{path}) : {exc}") from exc
        if response.status_code >= 400:
            raise SandboxError(
                f"{method} {path} -> HTTP {response.status_code} : {response.text[:300]}",
                status_code=response.status_code,
            )
        return response

    # --- état -------------------------------------------------------------

    def get_state(self) -> Dict[str, Any]:
        """État complet du SO-101F (status, joints, pose, move)."""
        state = self._request("GET", "/state/robot").json()["so101f"]
        self._sim_time = state.get("joints", {}).get("timestamp", self._sim_time)
        return state

    def is_connected(self) -> bool:
        return bool(self.get_state()["status"]["connected"])

    def is_idle(self) -> bool:
        """Vrai si le robot ne planifie ni n'exécute aucun mouvement."""
        move = self.get_state()["move"]["data"]
        return not any(
            (
                move["planning"],
                move["executing"],
                move["moving"],
                move["manipulator_executing"],
                move["gripper_executing"],
            )
        )

    def ensure_ready(self, timeout: Optional[float] = None) -> None:
        """Refuse toute commande si le robot est déconnecté ; s'il est occupé,
        attend qu'il se libère (``READY_TIMEOUT`` s) avant de refuser.

        Sans cette attente, la fin de course de la pince ou la stabilisation
        après un arrêt faisaient refuser tous les ordres suivants d'un coup.
        """
        state = self.get_state()
        if not state["status"]["connected"]:
            raise NotReadyError("robot non connecté : commande refusée")
        if WAIT_MODE == "tolerance":
            # La sandbox accepte un ordre pendant la fin de convergence du
            # précédent : seul compte que le robot soit connecté.
            return
        move = state["move"]["data"]
        if not any(
            (
                move["planning"],
                move["executing"],
                move["moving"],
                move["manipulator_executing"],
                move["gripper_executing"],
            )
        ):
            return
        try:
            self.wait_until_settled(timeout=READY_TIMEOUT if timeout is None else timeout, calm=0.5)
        except TimeoutError:
            raise NotReadyError(f"robot occupé (état {move['state']}) : commande refusée") from None

    def wait_until_idle(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Attend la fin du mouvement courant, avec timeout.

        Lève MotionFailedError si le mouvement terminé a échoué
        (``error_message`` remonté tel quel), TimeoutError si le délai expire.
        Retourne l'état final.
        """
        deadline = time.monotonic() + (timeout if timeout is not None else self.idle_timeout)
        stable = 0
        while True:
            state = self.get_state()
            move = state["move"]["data"]
            busy = any(
                (
                    move["planning"],
                    move["executing"],
                    move["moving"],
                    move["manipulator_executing"],
                    move["gripper_executing"],
                )
            )
            if busy:
                stable = 0
            else:
                # Deux lectures calmes de suite évitent de conclure trop tôt
                # juste après un POST, avant que MoveIt ne se déclare occupé.
                stable += 1
                if stable >= 2:
                    if move["has_result"] and not move["success"]:
                        raise MotionFailedError(
                            status=move["state"],
                            error_message=move["error_message"] or "échec du mouvement",
                        )
                    return state
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"robot toujours occupé après "
                    f"{timeout if timeout is not None else self.idle_timeout} s"
                )
            time.sleep(self.poll_interval)

    # --- images -----------------------------------------------------------

    def get_image(self, view: str) -> bytes:
        """Image PNG de la vue demandée (top_rgb, top_depth, gripper_rgb).

        ``top_depth`` est un PNG 16 bits en millimètres.
        """
        try:
            path = IMAGE_VIEWS[view]
        except KeyError:
            raise ValueError(f"vue inconnue {view!r} : {sorted(IMAGE_VIEWS)}") from None
        content = self._request("GET", path).content
        if not content.startswith(_PNG_SIGNATURE):
            raise SandboxError(f"réponse de {path} non PNG ({len(content)} octets)")
        return content

    # --- mouvements -------------------------------------------------------

    def move_pose(self, x: float, y: float, z: float, wait: bool = True) -> Dict[str, Any]:
        """Déplace le point piloté de la pince en (x, y, z) mètres, repère base_link.

        Ce point est ~11 cm en arrière du bout des mâchoires (TIP_OFFSET_M,
        compensé par le planificateur). Table : z = -0.02.
        """
        for name, value in (("x", x), ("y", y), ("z", z)):
            low, high = POSE_LIMITS[name]
            if not low <= value <= high:
                raise ValueError(f"{name}={value} m hors limites [{low}, {high}]")
        self.ensure_ready()
        body = self._request(
            "POST", "/move/pose/manipulator", json={"x": x, "y": y, "z": z}
        ).json()
        if not body.get("success"):
            raise MotionFailedError(
                status=body.get("status", "failed"),
                error_message=body.get("error") or "mouvement refusé",
                error_code=body.get("error_code"),
            )
        if wait:
            self._wait_motion(body)
        return body

    def _wait_motion(self, body: Dict[str, Any]) -> None:
        """Après un POST de mouvement réussi : à la tolérance près, ou au repos."""
        final = body.get("final_joints_deg")
        if WAIT_MODE == "tolerance" and isinstance(final, dict) and final:
            self._wait_joints(final)
        else:
            self.wait_until_idle()

    def _wait_joints(self, final: Dict[str, Any]) -> None:
        """Attend que l'état publié soit à JOINT_SETTLE_DEG des angles finaux.

        Le POST a déjà confirmé le mouvement : passé SETTLE_TIMEOUT, on rend
        la main sans erreur (seule la fin de convergence manque).
        """
        targets = {k: float(v) for k, v in final.items() if isinstance(v, (int, float))}
        deadline = time.monotonic() + SETTLE_TIMEOUT
        while True:
            joints = self.get_state()["joints"]["data"]
            if all(abs(float(joints.get(k, v)) - v) <= JOINT_SETTLE_DEG for k, v in targets.items()):
                return
            if time.monotonic() >= deadline:
                return
            time.sleep(self.poll_interval)

    def move_joints(self, wait: bool = True, **targets: float) -> Dict[str, Any]:
        """Déplace les articulations cibles (degrés), hors gripper.

        Seul un sous-ensemble peut être fourni ; les autres restent en place.
        """
        if not targets:
            raise ValueError("aucune articulation cible fournie")
        _check_joint_limits(targets)
        self.ensure_ready()
        body = self._request(
            "POST", "/move/joints/manipulator", json=dict(targets)
        ).json()
        if not body.get("success"):
            raise MotionFailedError(
                status=body.get("status", "failed"),
                error_message=body.get("error") or "mouvement refusé",
                error_code=body.get("error_code"),
            )
        if wait:
            self._wait_motion(body)
        return body

    def move_gripper(self, gripper: float, wait: bool = True) -> Dict[str, Any]:
        """Ouvre ou ferme la pince (degrés, [0, 94.9])."""
        low, high = GRIPPER_LIMIT
        if not low <= gripper <= high:
            raise ValueError(f"gripper={gripper} degrés hors limites [{low}, {high}]")
        self.ensure_ready()
        start = self.gripper_angle()
        try:
            body = self._request("POST", "/move/gripper", json={"gripper": gripper}).json()
        except SandboxError as exc:
            # La sandbox exécute la commande puis répond 500 (constaté le
            # 2026-12-17, confirmé par iQANTO) : on juge sur l'angle réel.
            if exc.status_code != 500:
                raise
            body = {"success": None, "http_status": 500}
        if not wait:
            return body
        closing = gripper < start
        angle = self._wait_gripper(gripper, start)
        reached = abs(angle - gripper) <= GRIPPER_TOLERANCE
        # Une ouverture presque complète suffit : la fin de course est lente.
        opened = not closing and angle >= gripper - GRIPPER_OPEN_TOLERANCE
        if reached or opened:
            if WAIT_MODE == "idle":
                # Attente complète : l'état repasse au repos ≈ 12 s plus tard.
                try:
                    self.wait_until_idle()
                except MotionFailedError:
                    pass  # l'angle fait foi (ex. « Action canceled » d'une commande précédente)
            return {**body, "gripper": angle}
        if closing and angle <= start - GRIPPER_TOLERANCE:
            # Pince bloquée avant la cible : un objet est entre les mâchoires. Une
            # course courte suffit (_wait_gripper a déjà attendu la fin de l'ordre) :
            # gros objet, presque au contact avant la fermeture. La caméra de la
            # pince confirme ensuite la prise.
            # Elle peut rester « en cours » tant qu'elle serre : attente courte.
            if WAIT_MODE == "idle":
                try:
                    self.wait_until_idle(timeout=GRIPPER_START_TIMEOUT)
                except (MotionFailedError, TimeoutError):
                    pass
            return {**body, "gripper": angle, "blocked": True}
        raise MotionFailedError(
            status="gripper_mismatch",
            error_message=f"pince à {angle:.1f} degrés au lieu de {gripper:.1f}",
        )

    def _wait_gripper(self, target: float, start: float) -> float:
        """Suit l'angle de la pince jusqu'à la cible, ou jusqu'à ce qu'il se fige.

        Les indicateurs de mouvement de /state/robot passent à « occupé » avec
        retard et la pince met plusieurs secondes : on juge donc sur l'angle.
        Il se fige soit sur la cible, soit sur un objet tenu entre les mâchoires.
        Sans vraie course vers la cible après GRIPPER_DEPART_TIMEOUT, et si la sandbox
        ne signale plus la pince en mouvement, on rend l'angle tel quel.
        """
        began = time.monotonic()
        deadline = began + self.idle_timeout
        previous: Optional[float] = None
        steady = 0
        opening = target > start
        while True:
            state = self.get_state()
            angle = float(state["joints"]["data"]["gripper"])
            if abs(angle - target) <= GRIPPER_TOLERANCE:
                return angle
            # Ouverture assez large : inutile d'attendre la fin de course lente.
            if opening and WAIT_MODE == "tolerance" and angle >= target - GRIPPER_OPEN_TOLERANCE:
                return angle
            # Un demi-degré de dérive après l'ouverture n'est pas un départ : il faut
            # une vraie course vers la cible (constaté le 18 décembre, S5 seed 1).
            travel = angle - start if opening else start - angle
            moved = travel >= GRIPPER_MIN_TRAVEL
            if previous is not None and abs(angle - previous) <= GRIPPER_STEADY_DEG:
                steady += 1
            else:
                steady = 0
            if moved and steady >= GRIPPER_STEADY_READS:
                return angle
            # La mâchoire peut buter plusieurs secondes sur un cube de travers avant
            # de le redresser : tant que la sandbox travaille, on attend.
            working = state["move"]["data"].get("gripper_executing", False)
            if not moved and not working and time.monotonic() - began >= GRIPPER_DEPART_TIMEOUT:
                return angle
            if time.monotonic() >= deadline:
                raise TimeoutError(f"pince toujours en mouvement après {self.idle_timeout} s")
            previous = angle
            time.sleep(self.poll_interval)

    def gripper_angle(self) -> float:
        """Angle réel de la pince, en degrés."""
        return float(self.get_state()["joints"]["data"]["gripper"])

    def stop(self) -> None:
        """Arrête le mouvement en cours (annulation MoveIt)."""
        self._request("POST", "/move/stop")

    # --- sandbox ----------------------------------------------------------

    def reset(self) -> bool:
        """Redémarre la sandbox complète. Attention : il faut parfois fermer
        puis rouvrir la fenêtre Gazebo pour la voir réapparaître."""
        body = self._request("POST", "/sandbox/reset").json()
        # Le schéma de l'API utilise « sucess » (faute côté serveur) : on lit les deux.
        return bool(body.get("sucess", body.get("success", False)))

    def load_scenario(self, scenario_id: str, seed: Optional[int] = None) -> bool:
        """Charge le scénario S1 à S9 (écrase la scène, respawne les objets)."""
        if scenario_id not in SCENARIO_IDS:
            raise ValueError(
                f"scénario inconnu {scenario_id!r} : parmi {list(SCENARIO_IDS)}"
            )
        body = self._request(
            "POST",
            f"/sandbox/scenario/{scenario_id}",
            json={"seed": seed},
        ).json()
        # La sandbox répond désormais {"seed": …} sans champ success : un 200
        # vaut chargement réussi (une erreur arrive en HTTP >= 400). Un ancien
        # « success: false » (ou « sucess », faute côté serveur) reste un refus.
        for cle in ("success", "sucess"):
            if cle in body and not body[cle]:
                return False
        # Juste après le chargement, la sandbox déclare le bras « moving »
        # quelques secondes (≈ 6 s constatées) : sans cette attente, la commande
        # suivante est refusée par ensure_ready, une fois sur deux selon le moment.
        self.wait_until_settled()
        return True

    def wait_until_settled(self, timeout: Optional[float] = None, calm: float = 1.0) -> Dict[str, Any]:
        """Attend que le bras reste au repos ``calm`` secondes de suite.

        Contrairement à ``wait_until_idle``, le résultat du dernier mouvement est
        ignoré : un mouvement arrêté ou raté avant un chargement ne doit pas
        empêcher de repartir de zéro. TimeoutError si le délai expire.
        """
        delay = timeout if timeout is not None else self.idle_timeout
        deadline = time.monotonic() + delay
        calm_since: Optional[float] = None
        while True:
            state = self.get_state()
            move = state["move"]["data"]
            busy = any(
                move[key]
                for key in ("planning", "executing", "moving", "manipulator_executing", "gripper_executing")
            )
            now = time.monotonic()
            if busy:
                calm_since = None
            elif calm_since is None:
                calm_since = now
            elif now - calm_since >= calm:
                return state
            if now >= deadline:
                raise TimeoutError(f"robot toujours occupé après {delay} s")
            time.sleep(self.poll_interval)

    # --- kinématique ------------------------------------------------------

    def forward_kinematics(self, **targets: float) -> Dict[str, float]:
        """Pose du repère terminal de la sandbox, sans mouvement.

        Les articulations et les angles roll, pitch, yaw sont en degrés.
        Les coordonnées x, y, z sont en mètres.
        """
        _check_joint_limits(targets)
        return self._request("POST", "/kinematics/forward", json=dict(targets)).json()
