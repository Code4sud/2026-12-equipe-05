"""Banc et survol sans accès au robot ni à la démo."""
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from config import settings
from robot.kinematics import forward, inverse
from robot.robot_api import SandboxClient, SandboxError
from scripts import banc, essais, survol
from vision import mesures
from vision.calibration import load_calibration, robot_to_pixel


class SandboxSimulee:
    bloque = False

    def __init__(self):
        self.commandes = []
        self.joints = dict.fromkeys(settings.JOINT_NAMES, 0)
        self.angle = 0
        dessus = np.full((720, 1280, 3), 140, np.uint8)
        dessus[348:372, 580:604] = (255, 0, 0)
        dessus[310:411, 700:801] = (225, 195, 160)
        profondeur = np.full((720, 1280), 1009, np.uint16)
        profondeur[348:372, 580:604] = 984
        pince = np.full((600, 800, 3), 140, np.uint8)
        pince[380:520, 325:475] = (255, 0, 0)
        self.images = {nom: cv2.imencode(".png", image)[1].tobytes() for nom, image in (
            ("top_rgb", dessus), ("top_depth", profondeur), ("gripper_rgb", pince))}

    def load_scenario(self, scenario, seed):
        self.commandes.append((scenario, seed))
        return True

    def get_image(self, vue):
        return self.images[vue]

    def get_state(self):
        return {"joints": {"data": {**self.joints, "gripper": self.angle}}}

    def gripper_angle(self):
        return self.angle

    def move_gripper(self, gripper):
        self.commandes.append(("pince", gripper))
        self.angle = gripper or 17.5
        return {"gripper": self.angle, "blocked": self.angle != gripper}

    def move_joints(self, **angles):
        self.commandes.append(("articulations", angles))
        self.joints.update(angles)

    def move_pose(self, x, y, z):
        self.commandes.append(("pose", (x, y, z)))


@pytest.fixture
def hors_ligne(monkeypatch, tmp_path):
    monkeypatch.setattr(essais, "DOSSIER", tmp_path)
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    monkeypatch.setattr(banc, "modeles_configures", lambda: pytest.fail("appel au LLM"))
    monkeypatch.setattr(settings, "GRASP_MODE", "joints")
    return SandboxSimulee()


@pytest.mark.parametrize("scenario", ["S1", "S3"])
def test_saisie_seule_jusqua_la_levee(hors_ligne, scenario):
    rapport = banc.essai(hors_ligne, scenario, 42, banc.CONSIGNES[scenario], True, True)
    dossier = Path(rapport["dossier"])
    assert rapport["statut"] == "success", rapport["cause"]
    assert hors_ligne.commandes[0] == (scenario, 42)
    assert [c["nom"] for c in rapport["captures"]] == [
        "01_approche", "02_fermeture", "03_levee", "04_fin"]
    assert all(e["phase"] == "pick" and e["duree_s"] >= 0 for e in rapport["etapes"])
    assert rapport["etapes"][-1]["etape"] == "lift"
    assert forward(hors_ligne.joints)[0][2] == pytest.approx(settings.APPROACH_Z)
    assert len(list(dossier.glob("*_annotee.png"))) == 4
    assert len(list(dossier.glob("*_gripper_rgb.png"))) == 4
    assert json.loads((dossier / "rapport.json").read_text()) == rapport
    assert "écart pince-cube" in (dossier / "rapport.txt").read_text()
    assert Path(rapport["journal"]).exists()


def test_survol_un_seul_mouvement_par_cube_et_repos(hors_ligne, tmp_path):
    lignes = survol.survol(hors_ligne, tmp_path)
    assert len(lignes) == 1
    assert forward(lignes[0]["commande"])[0][2] == pytest.approx(settings.APPROACH_Z)
    assert hors_ligne.commandes[-1] == ("pose", settings.SAFE_POSE)
    assert sum(n == "articulations" and len(v) == 5 for n, v in hors_ligne.commandes) == 1
    assert ("pince", settings.GRIPPER_GRASP) not in hors_ligne.commandes


def test_exclusion_et_demo_occupee(monkeypatch, tmp_path):
    monkeypatch.setattr(essais, "DOSSIER", tmp_path)
    mission = {"running": False}
    reponse = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"mission": mission})
    monkeypatch.setattr(essais.requests, "get", lambda *a, **kw: reponse)
    with essais.exclusivite():
        with pytest.raises(RuntimeError, match="autre essai"):
            with essais.exclusivite():
                pytest.fail()
        mission["running"] = True
        with pytest.raises(RuntimeError, match="occupée"):
            essais.ClientEssai().load_scenario("S1", 1)


def test_deux_erreurs_500_puis_reset_et_rechargement(monkeypatch):
    api = essais.ClientEssai()
    commandes = []
    etats = iter([500, 500, 200])

    def etat(self):
        if next(etats) == 500:
            raise SandboxError("état", status_code=500)
        return {"status": {"connected": True}}

    monkeypatch.setattr(SandboxClient, "get_state", etat)
    monkeypatch.setattr(api, "reset", lambda: commandes.append("reset") or True)
    monkeypatch.setattr(api, "load_scenario", lambda s, n: commandes.append((s, n)) or True)
    with pytest.raises(SandboxError):
        api.get_state()
    assert api.bloque
    essais.debloquer(api, "S1", 3)
    assert commandes == ["reset", ("S1", 3)]
    assert not api.bloque


def test_mesure_du_repere_visuel_independante_de_la_cible():
    calibration = load_calibration()
    joints = inverse(.26, .05, .08, jaw_offset=-.022)
    p, rotation = forward(joints, frame="sandbox")
    u, v, d = robot_to_pixel(*(p + rotation @ mesures._CROIX_M), calibration)
    image = np.full((720, 1280, 3), 180, np.uint8)
    profondeur = np.full(image.shape[:2], round(d * 1000), np.uint16)
    angles = {**joints, "gripper": 30}
    assert mesures.centre_pince(image, profondeur, angles, calibration) is None
    cv2.circle(image, (round(u), round(v)), 10, (0, 0, 0), -1)
    centre = mesures.centre_pince(image, profondeur, angles, calibration)
    assert centre == pytest.approx([.26, .05, .08], abs=.001)


def test_decalage_couleur_la_plus_proche():
    image = np.zeros((200, 300, 3), np.uint8)
    assert mesures.decalage_camera_pince(image, "blue") is None
    image[10:31, 10:31] = image[80:101, 160:181] = (220, 0, 0)
    assert mesures.decalage_camera_pince(image, "blue") == [20, -10]


@pytest.mark.parametrize("ecarts,conclusion", [
    ([1, 2, 1], "aucune correction"),
    ([10, 11, 12], "OPEN_JAW_OFFSET_M"),
    ([2, 8, 15], "calibration"),
    ([2, 8], "indéterminé"),
])
def test_diagnostic_du_survol(ecarts, conclusion):
    mesures_test = []
    for i, ecart in enumerate(ecarts):
        x = .24 + i * .06
        joints = inverse(x, 0, .08)
        _, rotation = forward(joints, frame="sandbox")
        mesures_test.append({
            "cube": {"position": {"x": x, "y": 0}},
            "joints": joints,
            "dessus": {"delta_xy_mm": (rotation[:2, 0] * ecart).tolist()},
        })
    assert conclusion in survol.diagnostic(mesures_test)


def test_refus_moveit_bloque_les_commandes_suivantes(monkeypatch):
    api = essais.ClientEssai()
    monkeypatch.setattr(essais, "verifier_demo", lambda: None)

    def rejet(*args, **kwargs):
        raise SandboxError("START_STATE_INVALID", status_code=400)

    monkeypatch.setattr(SandboxClient, "_request", rejet)
    with pytest.raises(SandboxError, match="START_STATE_INVALID"):
        api._request("POST", "/move/joints/manipulator")
    with pytest.raises(SandboxError, match="reset nécessaire"):
        api._request("POST", "/move/gripper")


def test_chargement_refuse_rapporte_sans_mouvement(hors_ligne, monkeypatch):
    monkeypatch.setattr(hors_ligne, "load_scenario", lambda *args: False)
    rapport = banc.essai(hors_ligne, "S1", 1, banc.CONSIGNES["S1"], False, True)
    assert rapport["statut"] == "failure"
    assert "Chargement refusé" in rapport["cause"]
    assert rapport["duree_s"] is None
    assert not hors_ligne.commandes
    assert [c["nom"] for c in rapport["captures"]] == ["01_fin"]


@pytest.mark.parametrize("panne_persistante", [False, True])
def test_reprise_unique_sur_la_meme_seed(hors_ligne, monkeypatch, panne_persistante):
    api = hors_ligne
    resets = []
    ouvrir = api.move_gripper

    def panne(gripper):
        if not resets or panne_persistante:
            api.bloque = True
            api.cause_blocage = "Deux erreurs HTTP 500 consécutives sur /state/robot."
            raise SandboxError("état indisponible")
        return ouvrir(gripper)

    def reset(client, scenario, seed):
        resets.append((scenario, seed))
        client.bloque = False
        client.load_scenario(scenario, seed)

    monkeypatch.setattr(api, "move_gripper", panne)
    monkeypatch.setattr(api, "stop", lambda: None, raising=False)
    monkeypatch.setattr(banc, "debloquer", reset)
    rapport = banc.essai(api, "S1", 2, banc.CONSIGNES["S1"], True, True)
    assert rapport["statut"] == ("failure" if panne_persistante else "success")
    assert resets == [("S1", 2)] * (2 if panne_persistante else 1)
    assert api.commandes.count(("S1", 2)) == len(resets) + 1
    incident = rapport["interruption"]
    assert "HTTP 500" in incident["cause"]
    assert incident["dossier"] != rapport["dossier"]
    assert (Path(incident["dossier"]) / "rapport.json").exists()


@pytest.mark.parametrize("scenario", ["S8", "S9"])
def test_consigne_ambigue_sans_mouvement(hors_ligne, scenario):
    rapport = banc.essai(hors_ligne, scenario, 42, banc.CONSIGNES[scenario], False, True)
    assert rapport["statut"] == "clarification_needed"
    assert hors_ligne.commandes == [(scenario, 42)]
