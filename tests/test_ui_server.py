import math
import threading
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from agent.agent import ToolCall
from agent.models import Scene
from agent.oreus import OreusError
from agent.perception import AlwaysSuccessVerifier, StaticSceneObserver
from agent.ui_server import (
    _GEMINI_MODELE,
    _GEMINI_URL,
    _GeminiToolModel,
    _creer_controle_prise,
    _creer_gemini,
    _creer_verificateur,
    create_app,
)
from config.settings import SAFE_POSE
from robot.robot_api import SandboxClient, SandboxError
from vision import calibration


SCENE = Scene.model_validate({
    "objects": [
        {"id": "bleu", "type": "cube", "color": "blue", "size": "small",
         "position": {"x": 0.20, "y": 0.0, "z": 0.0}},
        {"id": "rouge_petit", "type": "cube", "color": "red", "size": "small",
         "position": {"x": 0.20, "y": 0.05, "z": 0.0}},
        {"id": "rouge_grand", "type": "cube", "color": "red", "size": "large",
         "position": {"x": 0.20, "y": -0.05, "z": 0.0}},
    ],
    "platforms": [{"id": "plateau_bleu", "color": "blue", "position": {"x": 0.25, "y": 0.15}}],
})
CONSIGNE = "Dépose le cube bleu sur le plateau bleu."
CONSIGNE_AMBIGUE = "Dépose le cube rouge sur le plateau bleu."
ORIGINE = "http://127.0.0.1:8765"
IMAGES = Path(__file__).parent / "fixtures" / "scenes"


class FauxClient:
    def __init__(self):
        self.appels = []
        self.chargement_accepte = True
        self.arret_en_erreur = False
        self.bloquer_mouvement = False
        self.mouvement_commence = threading.Event()
        self.mouvement_libere = threading.Event()

    def load_scenario(self, scenario, seed):
        self.appels.append(("load_scenario", scenario, seed))
        if self.bloquer_mouvement:
            self.mouvement_commence.set()
            assert self.mouvement_libere.wait(5), "Le test doit libérer le chargement."
        return self.chargement_accepte

    def move_pose(self, x, y, z, wait=True):
        self.appels.append(("move_pose", x, y, z))
        if self.bloquer_mouvement:
            self.mouvement_commence.set()
            assert self.mouvement_libere.wait(5), "Le test doit libérer le mouvement."

    def move_gripper(self, gripper, wait=True):
        self.appels.append(("move_gripper", gripper))

    def move_joints(self, wait=True, **cibles):
        self.appels.append(("move_joints", cibles))

    def stop(self):
        self.appels.append(("stop",))
        if self.arret_en_erreur:
            raise SandboxError("Arrêt refusé par le simulateur.")

    def get_state(self):
        self.appels.append(("get_state",))
        return {}

    def get_image(self, vue):
        self.appels.append(("get_image", vue))
        return (IMAGES / f"S1_{vue.removeprefix('top_')}.png").read_bytes()


class FabriqueClients:
    def __init__(self):
        self.clients = []
        self.arret_en_erreur = False

    def __call__(self):
        client = FauxClient()
        client.arret_en_erreur = self.arret_en_erreur
        self.clients.append(client)
        return client


def _client(**options):
    fabrique = FabriqueClients()
    options.setdefault("observer_factory", lambda api: StaticSceneObserver(SCENE))
    # Scène figée : la vérification visuelle de #10 conclurait toujours à l'échec.
    options.setdefault("verifier_factory", lambda api: AlwaysSuccessVerifier("Mouvement exécuté."))
    options.setdefault("grasp_check_factory", lambda api, observer: None)
    options.setdefault("model_factory", lambda: None)
    options.setdefault("fallback_model_factory", lambda: None)
    return TestClient(create_app(api_factory=fabrique, **options)), fabrique


def _etat(client, since=0, messages_since=0):
    reponse = client.get("/ui/state", params={"since": since, "messages_since": messages_since})
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


def _attendre_fin(client, identifiant):
    limite = time.monotonic() + 5
    while time.monotonic() < limite:
        etat = _etat(client)
        if not etat["mission"]["running"]:
            assert etat["mission"]["id"] == identifiant
            return etat
        time.sleep(0.005)
    pytest.fail(f"La mission {identifiant} ne s'est pas terminée.")


def _lancer(client, phrase=CONSIGNE):
    reponse = client.post("/ui/mission", json={"phrase": phrase})
    assert reponse.status_code == 202, reponse.text
    return reponse.json()["id"]


def _verifier_erreur(reponse, code):
    assert reponse.status_code == code, reponse.text
    assert set(reponse.json()) == {"error"}
    assert reponse.json()["error"]


def test_etat_initial_et_validation_du_curseur():
    client, fabrique = _client()
    with client:
        assert client.get("/ui/state").json() == {
            "mission": {"id": None, "running": False, "scenario": None, "seed": None,
                        "loading": False, "journal_start": 0},
            "system": {"agent": "idle", "robot": "idle", "vision": "unknown"},
            "scene": None, "plan": None, "result": None, "journal": [], "next": 0,
            "joints": None, "pose": None, "messages": [], "messages_next": 0,
        }
        for invalide in ("-1", "1.5", ""):
            _verifier_erreur(client.get("/ui/state", params={"since": invalide}), 400)
    assert fabrique.clients[0].appels == []


def test_erreurs_de_route_et_de_corps_en_json():
    client, _ = _client()
    with client:
        _verifier_erreur(client.get("/ui/inconnue"), 404)
        _verifier_erreur(client.get("/ui/state/"), 404)
        _verifier_erreur(client.get("/ui/mission"), 405)
        _verifier_erreur(client.post("/ui/mission", content="{"), 400)
        _verifier_erreur(client.post("/ui/mission", json=[]), 400)


def test_scenario_recree_agent_et_remet_journal_a_zero():
    client, fabrique = _client()
    with client:
        _verifier_erreur(client.post("/ui/scenario/S10"), 400)
        for invalide in (True, "4", 4.0):
            _verifier_erreur(client.post("/ui/scenario/S1", json={"seed": invalide}), 400)
        assert fabrique.clients[0].appels == []

        avant = _attendre_fin(client, _lancer(client, CONSIGNE_AMBIGUE))
        appels = fabrique.clients[0].appels
        assert appels == []
        assert avant["result"]["status"] == "clarification_needed"
        reponse = client.post("/ui/scenario/S2", json={"seed": 4})
        assert reponse.status_code == 200
        assert reponse.json() == {"scenario": "S2", "seed": 4}
        assert appels == [("load_scenario", "S2", 4), ("move_pose", *SAFE_POSE)]

        apres = _etat(client, since=avant["next"])
        assert apres["journal"] == []
        assert 0 == apres["next"] < avant["next"]
        assert apres["scene"] is apres["plan"] is apres["result"] is None
        assert apres["mission"] == {
            "id": "m1", "running": False, "scenario": "S2", "seed": 4,
            "loading": False, "journal_start": 0,
        }
        _verifier_erreur(client.post("/ui/answer", json={"text": "le grand"}), 409)


@pytest.mark.parametrize("corps", [{}, {"json": {}}, {"json": {"seed": None}}])
def test_scenario_tire_une_seed_si_absente(corps):
    client, fabrique = _client()
    with client:
        reponse = client.post("/ui/scenario/S9", **corps)
        assert reponse.status_code == 200
        scenario, seed = reponse.json()["scenario"], reponse.json()["seed"]
        assert scenario == "S9"
        assert type(seed) is int and 0 <= seed <= 9999
        assert fabrique.clients[0].appels == [("load_scenario", "S9", seed), ("move_pose", *SAFE_POSE)]


def test_scenario_refuse_par_la_sandbox():
    client, fabrique = _client()
    fabrique.clients[0].chargement_accepte = False
    with client:
        _verifier_erreur(client.post("/ui/scenario/S1", json={"seed": 4}), 502)
        assert _etat(client)["mission"]["scenario"] is None
    assert fabrique.clients[0].appels == [("load_scenario", "S1", 4)]


def test_missions_successives_et_journal_incremental():
    client, fabrique = _client()
    with client:
        for invalide in ({}, {"phrase": "  "}, {"phrase": 4}):
            _verifier_erreur(client.post("/ui/mission", json=invalide), 400)
        assert fabrique.clients[0].appels == []

        premiere = _lancer(client)
        assert premiere == "m1"
        avant = _attendre_fin(client, premiere)
        assert avant["result"]["status"] == "success"
        assert avant["system"] == {"agent": "done", "robot": "idle", "vision": "ready"}
        assert avant["scene"] == SCENE.model_dump(mode="json")
        assert avant["plan"]["actions"][0]["object_id"] == "bleu"
        assert avant["next"] == len(avant["journal"]) > 0
        assert set(avant["journal"][0]) == {"index", "name", "arguments", "result", "error", "timestamp", "at"}
        assert _etat(client, since=1)["journal"] == avant["journal"][1:]

        seconde = _lancer(client)
        assert seconde == "m2"
        apres = _attendre_fin(client, seconde)
        assert apres["result"]["status"] == "success"
        delta = _etat(client, since=avant["next"])
        assert delta["journal"] == apres["journal"][avant["next"]:]
        assert delta["journal"][0]["index"] == avant["next"]
        assert delta["next"] == apres["next"] > avant["next"]
        assert _etat(client, since=apres["next"])["journal"] == []


def test_precision_courte_reprend_la_consigne_sur_le_meme_agent():
    client, fabrique = _client()
    with client:
        _verifier_erreur(client.post("/ui/answer", json={"text": "le grand"}), 409)
        avant = _attendre_fin(client, _lancer(client, CONSIGNE_AMBIGUE))
        assert avant["system"]["agent"] == "waiting_user"
        assert avant["result"]["status"] == "clarification_needed"
        assert "deux cubes rouges" in avant["result"]["clarification_question"]
        assert avant["plan"] is None
        assert fabrique.clients[0].appels == []
        _verifier_erreur(client.post("/ui/answer", json={"text": "  "}), 400)

        reponse = client.post("/ui/answer", json={"text": "le grand"})
        assert reponse.status_code == 202
        assert reponse.json() == {"id": "m2"}
        apres = _attendre_fin(client, "m2")
        assert apres["result"]["status"] == "success"
        assert apres["plan"]["actions"][0]["object_id"] == "rouge_grand"
        assert apres["journal"][:avant["next"]] == avant["journal"]
        assert any(appel[0] == "move_gripper" for appel in fabrique.clients[0].appels)


def test_arret_immediat_pendant_un_mouvement_et_rearmement():
    client, fabrique = _client()
    robot = fabrique.clients[0]
    robot.bloquer_mouvement = True
    with client:
        mission = _lancer(client)
        try:
            assert robot.mouvement_commence.wait(5)
            assert _etat(client)["system"] == {"agent": "executing", "robot": "moving", "vision": "ready"}
            _verifier_erreur(client.post("/ui/mission", json={"phrase": CONSIGNE}), 409)
            _verifier_erreur(client.post("/ui/answer", json={"text": "le grand"}), 409)
            _verifier_erreur(client.post("/ui/scenario/S1"), 409)
            reponse = client.post("/ui/stop")
            assert reponse.status_code == 200
            assert reponse.json() == {"stopped": True}
            assert [appel for api in fabrique.clients[1:] for appel in api.appels if appel[0] == "stop"] == [("stop",)]
            en_cours = _etat(client)
            assert en_cours["mission"]["running"]
            assert en_cours["system"]["robot"] == "stopped"
        finally:
            robot.mouvement_libere.set()

        fin = _attendre_fin(client, mission)
        assert fin["system"]["agent"] == "error"
        assert fin["system"]["robot"] == "stopped"
        assert fin["result"]["status"] == "failure"
        assert "arrêt d'urgence" in fin["result"]["last_error"]
        assert [appel[0] for appel in robot.appels] == ["move_pose"]

        nouvel_essai = _attendre_fin(client, _lancer(client))
        assert nouvel_essai["system"]["robot"] == "stopped"
        assert nouvel_essai["result"]["status"] == "failure"
        assert [appel[0] for appel in robot.appels] == ["move_pose"]

        robot.chargement_accepte = False
        _verifier_erreur(client.post("/ui/scenario/S1"), 502)
        assert _etat(client)["system"]["robot"] == "stopped"
        robot.chargement_accepte = True
        assert client.post("/ui/scenario/S1").status_code == 200
        assert _etat(client)["system"]["robot"] == "idle"
        assert _attendre_fin(client, _lancer(client))["result"]["status"] == "success"


def test_arret_intercepte_le_post_apres_le_controle_de_disponibilite(monkeypatch):
    controle_commence = threading.Event()
    controle_libere = threading.Event()
    requetes = []

    def attendre_disponibilite(api):
        controle_commence.set()
        assert controle_libere.wait(5), "Le test doit libérer le contrôle de disponibilité."

    def requete(api, methode, chemin, **options):
        requetes.append((methode, chemin))

    monkeypatch.setattr(SandboxClient, "ensure_ready", attendre_disponibilite)
    monkeypatch.setattr(SandboxClient, "_request", requete)
    app = create_app(observer_factory=lambda api: StaticSceneObserver(SCENE), model_factory=lambda: None)
    with TestClient(app) as client:
        mission = _lancer(client)
        try:
            assert controle_commence.wait(5)
            assert client.post("/ui/stop").status_code == 200
        finally:
            controle_libere.set()
        assert _attendre_fin(client, mission)["result"]["status"] == "failure"
    assert [requete for requete in requetes if requete[0] == "POST"] == [("POST", "/move/stop")]


def test_arret_en_erreur_renvoie_502():
    client, fabrique = _client()
    fabrique.arret_en_erreur = True
    with client:
        _verifier_erreur(client.post("/ui/stop"), 502)
        assert _etat(client)["system"]["robot"] == "error"
    assert [appel for api in fabrique.clients for appel in api.appels if appel[0] != "get_state"] == [("stop",)]


def test_erreur_oreus_absorbee_par_agent_declenche_le_repli():
    class ModeleEnPanne:
        def next_step(self, historique, outils):
            if historique[-1]["role"] == "user":
                return ToolCall(name="detect_objects")
            raise OreusError("Oreus ne répond plus.")

    client, fabrique = _client(model_factory=ModeleEnPanne)
    with client:
        etat = _attendre_fin(client, _lancer(client))
    assert etat["system"]["agent"] == "done"
    assert etat["result"]["status"] == "success"
    repli, = [ligne for ligne in etat["journal"] if ligne["name"] == "repli_oreus"]
    assert repli["error"] == "Oreus ne répond plus."
    assert "déterministe" in repli["result"]
    assert any(appel[0] == "move_gripper" for appel in fabrique.clients[0].appels)


def test_texte_oreus_sans_outil_declenche_le_repli():
    class ModeleMuet:
        def next_step(self, historique, outils):
            return "Model provider request failed"

    client, fabrique = _client(model_factory=ModeleMuet)
    with client:
        etat = _attendre_fin(client, _lancer(client))
    assert etat["result"]["status"] == "success"
    repli, = [ligne for ligne in etat["journal"] if ligne["name"] == "repli_oreus"]
    assert "Model provider request failed" in repli["error"]
    assert any(appel[0] == "move_gripper" for appel in fabrique.clients[0].appels)


def test_texte_oreus_apres_un_mouvement_ne_rejoue_pas_la_mission():
    class ModeleBavard:
        def next_step(self, historique, outils):
            if not any(message["role"] == "tool" for message in historique):
                return ToolCall(name="move_robot")
            return "Je m'arrête là."

    client, fabrique = _client(model_factory=ModeleBavard)
    with client:
        etat = _attendre_fin(client, _lancer(client))
    assert etat["result"]["status"] == "failure"
    assert not [ligne for ligne in etat["journal"] if ligne["name"] == "repli_oreus"]
    depots = [appel for appel in fabrique.clients[0].appels if appel[0] == "move_gripper"]
    assert depots and len([ligne for ligne in etat["journal"] if ligne["name"] == "move_robot"]) == 1


class ModeleScript:
    """Modèle qui enchaîne les outils de la mission, comme un LLM obéissant."""

    SCRIPT = ("detect_objects", "move_robot", "verify_result")

    def __init__(self):
        self.appels = 0

    def next_step(self, historique, outils):
        self.appels += 1
        faits = sum(message["role"] == "tool" for message in historique)
        return ToolCall(name=self.SCRIPT[faits]) if faits < len(self.SCRIPT) else "Terminé."


class ModeleTexte:
    def __init__(self, texte="Model provider request failed"):
        self.texte = texte

    def next_step(self, historique, outils):
        return self.texte


def _replis(etat):
    return [(ligne["name"], ligne["result"]) for ligne in etat["journal"] if ligne["name"].startswith("repli_")]


def test_oreus_en_panne_bascule_sur_gemini():
    gemini = ModeleScript()
    client, fabrique = _client(model_factory=ModeleTexte, fallback_model_factory=lambda: gemini)
    with client:
        etat = _attendre_fin(client, _lancer(client))
    assert etat["result"]["status"] == "success"
    assert _replis(etat) == [("repli_oreus", "Nouvel essai avec Gemini.")]
    assert gemini.appels >= 3
    assert len([ligne for ligne in etat["journal"] if ligne["name"] == "move_robot"]) == 1
    assert any(appel[0] == "move_gripper" for appel in fabrique.clients[0].appels)


def test_oreus_et_gemini_en_panne_basculent_sur_le_deterministe():
    client, fabrique = _client(
        model_factory=ModeleTexte, fallback_model_factory=lambda: ModeleTexte("quota dépassé"),
    )
    with client:
        etat = _attendre_fin(client, _lancer(client))
    assert etat["result"]["status"] == "success"
    assert _replis(etat) == [
        ("repli_oreus", "Nouvel essai avec Gemini."),
        ("repli_gemini", "Nouvel essai avec le traitement déterministe."),
    ]
    gemini, = [ligne for ligne in etat["journal"] if ligne["name"] == "repli_gemini"]
    assert "Gemini a répondu sans appeler d'outil : quota dépassé" == gemini["error"]
    assert any(appel[0] == "move_gripper" for appel in fabrique.clients[0].appels)


def test_gemini_seul_quand_oreus_absent():
    gemini = ModeleScript()
    client, _ = _client(fallback_model_factory=lambda: gemini)
    with client:
        etat = _attendre_fin(client, _lancer(client))
    assert etat["result"]["status"] == "success"
    assert _replis(etat) == []
    assert gemini.appels >= 3


def test_panne_du_modele_apres_un_mouvement_ne_rejoue_pas_la_mission():
    class ModeleQuiTombe:
        def next_step(self, historique, outils):
            if not any(message["role"] == "tool" for message in historique):
                return ToolCall(name="move_robot")
            raise OreusError("coupure réseau")

    client, _ = _client(model_factory=ModeleQuiTombe, fallback_model_factory=ModeleScript)
    with client:
        etat = _attendre_fin(client, _lancer(client))
    assert etat["result"]["status"] == "failure"
    assert _replis(etat) == []
    assert len([ligne for ligne in etat["journal"] if ligne["name"] == "move_robot"]) == 1


def test_gemini_configure_par_l_environnement(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_BASE_URL", raising=False)
    assert _creer_gemini() is None
    monkeypatch.setenv("GEMINI_API_KEY", " cle-de-test ")
    modele = _creer_gemini()
    assert (modele.base_url, modele.api_key, modele.model) == (_GEMINI_URL, "cle-de-test", _GEMINI_MODELE)
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-pro")
    assert _creer_gemini().model == "gemini-2.5-pro"


def test_exception_finale_apparait_dans_etat_et_journal():
    class ObservateurEnPanne:
        def observe(self):
            raise RuntimeError("Caméra indisponible.")

    client, fabrique = _client(observer_factory=lambda api: ObservateurEnPanne())
    with client:
        etat = _attendre_fin(client, _lancer(client))
    assert etat["system"] == {"agent": "error", "robot": "idle", "vision": "unknown"}
    assert etat["result"]["status"] == "failure"
    assert "Caméra indisponible" in etat["result"]["last_error"]
    assert "Caméra indisponible" in etat["journal"][-1]["error"]
    assert fabrique.clients[0].appels == []


def test_mission_independante_de_la_boucle_de_la_requete():
    client, fabrique = _client()
    robot = fabrique.clients[0]
    robot.bloquer_mouvement = True
    mission = _lancer(client)
    try:
        assert robot.mouvement_commence.wait(5)
    finally:
        robot.mouvement_libere.set()
    assert _attendre_fin(client, mission)["result"]["status"] == "success"


def test_observation_depuis_scene_file(monkeypatch, tmp_path):
    chemin = tmp_path / "scene.json"
    chemin.write_text(SCENE.model_dump_json(), encoding="utf-8")
    monkeypatch.setenv("SCENE_FILE", str(chemin))
    fabrique = FabriqueClients()
    app = create_app(api_factory=fabrique, model_factory=lambda: None)
    with TestClient(app) as client:
        assert _attendre_fin(client, _lancer(client))["scene"] == SCENE.model_dump(mode="json")
    assert all(appel[0] != "get_image" for appel in fabrique.clients[0].appels)


def test_observation_camera_meme_sans_calibration(monkeypatch):
    def calibration_absente():
        raise FileNotFoundError("Calibration absente.")

    monkeypatch.delenv("SCENE_FILE", raising=False)
    monkeypatch.setattr(calibration, "load_calibration", calibration_absente)
    fabrique = FabriqueClients()
    app = create_app(api_factory=fabrique, model_factory=lambda: None)
    with TestClient(app) as client:
        etat = _attendre_fin(client, _lancer(client))
    assert etat["system"]["vision"] == "ready"
    assert etat["result"]["status"] == "failure"
    assert etat["scene"]["objects"]
    assert all(objet["position"] is None for objet in etat["scene"]["objects"])
    appels = fabrique.clients[0].appels
    assert appels[::2] == [("get_image", "top_rgb")] * (len(appels) // 2)
    assert appels[1::2] == [("get_image", "top_depth")] * (len(appels) // 2)


def test_cors_limite_aux_origines_de_demo(monkeypatch):
    monkeypatch.delenv("UI_ALLOWED_ORIGINS", raising=False)
    client, _ = _client()
    origine_refusee = "https://exemple.invalid"
    with client:
        for origine in (ORIGINE, "http://localhost:8765", "https://code4sud.github.io"):
            assert client.get("/ui/state", headers={"Origin": origine}).headers[
                "access-control-allow-origin"
            ] == origine
        assert "access-control-allow-origin" not in client.get("/ui/state", headers={
            "Origin": origine_refusee,
        }).headers
        en_tetes = {
            "Origin": ORIGINE,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type",
        }
        prevol = client.options("/ui/mission", headers=en_tetes)
        assert prevol.status_code == 200
        assert prevol.json() == {}
        assert prevol.headers["access-control-allow-origin"] == ORIGINE
        assert prevol.headers["access-control-allow-methods"] == "GET, POST, OPTIONS"
        _verifier_erreur(client.options("/ui/mission", headers={**en_tetes, "Origin": origine_refusee}), 400)


def test_cors_peut_etre_surcharge(monkeypatch):
    origine = "http://localhost:9000"
    monkeypatch.setenv("UI_ALLOWED_ORIGINS", f" {origine} , https://exemple.invalid ")
    client, _ = _client()
    with client:
        assert client.get("/ui/state", headers={"Origin": origine}).headers["access-control-allow-origin"] == origine
        assert "access-control-allow-origin" not in client.get("/ui/state", headers={"Origin": ORIGINE}).headers


def test_profondeur_relayee_avec_cors_par_un_client_a_part():
    client, fabrique = _client()
    with client:
        reponse = client.get("/ui/depth", headers={"Origin": ORIGINE})
        assert reponse.status_code == 200
        assert reponse.headers["content-type"] == "image/png"
        assert reponse.headers["cache-control"] == "no-store"
        assert reponse.headers["access-control-allow-origin"] == ORIGINE
        assert reponse.content == (IMAGES / "S1_depth.png").read_bytes()

        # L'arrêt d'urgence bloque le client de mission, pas la profondeur.
        assert client.post("/ui/stop").status_code == 200
        assert client.get("/ui/depth").status_code == 200
        mission, images = fabrique.clients[0], fabrique.clients[1]
        assert mission.appels == []
        assert images.appels == [("get_image", "top_depth")] * 2


def test_profondeur_indisponible_renvoie_502(monkeypatch):
    def refuser(self, vue):
        raise SandboxError("caméra muette")

    monkeypatch.setattr(FauxClient, "get_image", refuser)
    client, _ = _client()
    with client:
        _verifier_erreur(client.get("/ui/depth"), 502)


def test_gemini_renvoie_la_thought_signature_au_tour_suivant():
    class Reponse:
        status_code = 200

        def __init__(self, message):
            self._message = message
            self.text = ""

        def json(self):
            return {"choices": [{"message": self._message}]}

    class Session:
        def __init__(self):
            self.corps = []

        def post(self, url, json, headers, timeout):
            self.corps.append(json)
            return Reponse({"tool_calls": [{
                "id": "x", "type": "function",
                "function": {"name": "observe_scene", "arguments": "{}"},
                "extra_content": {"google": {"thought_signature": "sig-1"}},
            }]})

    session = Session()
    modele = _GeminiToolModel(base_url=_GEMINI_URL, api_key="cle", model=_GEMINI_MODELE, session=session)
    historique = [{"role": "user", "content": CONSIGNE}]
    decision = modele.next_step(historique)
    assert decision.name == "observe_scene"
    historique += [
        {"role": "assistant", "content": "", "tool_calls": [{
            "id": "call-1", "type": "function", "function": {"name": "observe_scene", "arguments": "{}"},
        }]},
        {"role": "tool", "name": "observe_scene", "tool_call_id": "call-1", "content": "{}"},
    ]
    modele.next_step(historique)
    appel, = [m for m in session.corps[1]["messages"] if m["role"] == "assistant"][0]["tool_calls"]
    assert appel["extra_content"] == {"google": {"thought_signature": "sig-1"}}
    assert "extra_content" not in historique[1]["tool_calls"][0]


def test_verification_de_10_branchee_par_defaut(monkeypatch):
    # Scène figée et caméra pince muette : le cube n'a jamais quitté sa place,
    # le contrôle de prise doit donc refuser d'enchaîner sur le dépôt.
    monkeypatch.delenv("SCENE_FILE", raising=False)
    client, fabrique = _client(
        verifier_factory=_creer_verificateur, grasp_check_factory=_creer_controle_prise
    )
    with client:
        etat = _attendre_fin(client, _lancer(client))
    assert etat["result"]["status"] == "failure"
    prises = [ligne for ligne in etat["journal"] if ligne["name"] == "move_robot"]
    assert prises and "prise ratée" in (prises[0]["error"] or "")
    assert ("get_image", "gripper_rgb") in fabrique.clients[0].appels


def test_scene_figee_garde_le_verdict_provisoire(monkeypatch, tmp_path):
    monkeypatch.setenv("SCENE_FILE", str(tmp_path / "scene.json"))
    assert isinstance(_creer_verificateur(None), AlwaysSuccessVerifier)
    assert _creer_controle_prise(None, None) is None


def test_chargement_publie_et_bloque_les_autres_ordres():
    client, fabrique = _client()
    robot = fabrique.clients[0]
    robot.bloquer_mouvement = True
    resultat = {}
    with client:
        fil = threading.Thread(target=lambda: resultat.update(r=client.post("/ui/scenario/S1", json={"seed": 4})))
        fil.start()
        try:
            assert robot.mouvement_commence.wait(5)
            assert _etat(client)["mission"]["loading"] is True
            _verifier_erreur(client.post("/ui/scenario/S2"), 409)
            _verifier_erreur(client.post("/ui/mission", json={"phrase": CONSIGNE}), 409)
        finally:
            robot.mouvement_libere.set()
            fil.join(5)
        assert resultat["r"].status_code == 200
        assert _etat(client)["mission"]["loading"] is False

def test_etapes_visibles_pendant_le_mouvement_et_plan_conserve():
    client, fabrique = _client()
    robot = fabrique.clients[0]
    robot.bloquer_mouvement = True
    with client:
        mission = _lancer(client)
        try:
            assert robot.mouvement_commence.wait(5)
            pendant = _etat(client)
            assert pendant["plan"]["actions"][0]["object_id"] == "bleu"
            debut = pendant["journal"][-1]
            assert debut["name"] == "robot_step"
            assert debut["arguments"]["step"] == "approach"
            assert debut["arguments"]["target"]
            assert "start" not in debut["arguments"]
            assert not any(ligne["name"] == "move_robot" for ligne in pendant["journal"])
        finally:
            robot.mouvement_libere.set()

        fin = _attendre_fin(client, mission)
        assert fin["plan"] == pendant["plan"]
        etapes = [ligne for ligne in fin["journal"] if ligne["name"] == "robot_step"]
        assert [ligne["arguments"]["step"] for ligne in etapes[::2]] == [
            "approach", "open", "lower", "close", "lift", "approach", "lower", "open", "retract",
            "retract", "clear_view",
        ]
        for debut, fin_etape in zip(etapes[::2], etapes[1::2]):
            assert fin_etape["arguments"]["start"] == debut["index"]
            assert fin_etape["result"]["action"] == debut["arguments"]["step"]
        assert any(ligne["name"] == "move_robot" for ligne in fin["journal"])


def test_telemetrie_en_arriere_plan_et_http_500(monkeypatch):
    lecture_commence = threading.Event()
    lecture_liberee = threading.Event()
    panne = threading.Event()

    def lire(api):
        api.appels.append(("get_state",))
        lecture_commence.set()
        assert lecture_liberee.wait(5)
        if panne.is_set():
            raise SandboxError("Télémétrie indisponible.", status_code=500)
        return {"joints": {"data": {"shoulder_pan": 30}}, "pose": {"data": {"z": 0.12}}}

    monkeypatch.setattr(FauxClient, "get_state", lire)
    client, fabrique = _client()
    with client:
        assert _etat(client)["joints"] is None
        try:
            assert lecture_commence.wait(5)
            assert _etat(client)["pose"] is None
            robot, telemetrie = fabrique.clients
            assert robot.appels == []
            assert telemetrie.appels == [("get_state",)]
        finally:
            lecture_liberee.set()

        limite = time.monotonic() + 5
        while (etat := _etat(client))["pose"] is None and time.monotonic() < limite:
            time.sleep(0.005)
        assert etat["pose"] == {"z": 0.12}
        articulation, = etat["joints"]
        assert articulation["name"] == "shoulder_pan"
        assert articulation["value"] == pytest.approx(math.pi / 6)

        panne.set()
        while (etat := _etat(client))["pose"] is not None and time.monotonic() < limite:
            time.sleep(0.005)
        assert etat["pose"] is etat["joints"] is None


def test_messages_du_modele_avec_appel_et_conclusion():
    class ModeleAvecTexte(ModeleScript):
        def next_step(self, historique, outils):
            decision = super().next_step(historique, outils)
            if isinstance(decision, ToolCall):
                if decision.name == "move_robot":
                    return ToolCall(name="move_robot", content="Je déplace le cube bleu.")
                return decision
            assert outils == []
            assert any(message.get("content") == "Je déplace le cube bleu." for message in historique)
            return "Le dépôt est vérifié."

    client, _ = _client(model_factory=ModeleAvecTexte)
    with client:
        etat = _attendre_fin(client, _lancer(client))
        assert etat["result"]["status"] == "success"
        assert etat["messages"] == [
            {"index": 0, "text": "Je déplace le cube bleu."},
            {"index": 1, "text": "Le dépôt est vérifié."},
        ]
        assert etat["messages_next"] == 2
        assert _etat(client, messages_since=1)["messages"] == etat["messages"][1:]
        assert _etat(client, messages_since=2)["messages"] == []
