import json
import math
import threading
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from agent import ui_server
from agent.models import Scene
from agent.perception import AlwaysSuccessVerifier, StaticSceneObserver
from agent.ui_server import (
    _creer_controle_prise,
    _creer_verificateur,
    create_app,
)
from config.settings import SAFE_POSE
from robot.robot_api import SandboxClient, SandboxError
from verification.verifier import Check
from vision import calibration

pytestmark = pytest.mark.usefixtures("mode_pose")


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


@pytest.fixture(autouse=True)
def _desactiver_journaux_par_defaut(monkeypatch):
    monkeypatch.setenv("LOG_DIR", "")
    monkeypatch.delenv("LOG_IMAGES", raising=False)


def _client(**options):
    fabrique = FabriqueClients()
    options.setdefault("observer_factory", lambda api: StaticSceneObserver(SCENE))
    # Scène figée : la vérification visuelle de #10 conclurait toujours à l'échec.
    options.setdefault("verifier_factory", lambda api: AlwaysSuccessVerifier("Mouvement exécuté."))
    options.setdefault("grasp_check_factory", lambda api, observer: None)
    options.setdefault("modeles_factory", list)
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
            "joints": None, "pose": None, "fournisseur": None, "messages": [], "messages_next": 0,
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
            "id": avant["mission"]["id"], "running": False, "scenario": "S2", "seed": 4,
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
        avant = _attendre_fin(client, premiere)
        assert avant["result"]["status"] == "success"
        assert avant["system"] == {"agent": "done", "robot": "idle", "vision": "ready"}
        assert avant["scene"] == SCENE.model_dump(mode="json")
        assert avant["plan"]["actions"][0]["object_id"] == "bleu"
        assert avant["next"] == len(avant["journal"]) > 0
        assert set(avant["journal"][0]) == {"index", "name", "arguments", "result", "error", "timestamp", "at"}
        assert _etat(client, since=1)["journal"] == avant["journal"][1:]

        seconde = _lancer(client)
        assert seconde != premiere
        apres = _attendre_fin(client, seconde)
        assert apres["result"]["status"] == "success"
        delta = _etat(client, since=avant["next"], messages_since=avant["messages_next"])
        assert [m["text"] for m in delta["messages"]] == [m["text"] for m in avant["messages"]]
        assert delta["messages"][0]["index"] == avant["messages_next"]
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
        assert reponse.json()["id"] != avant["mission"]["id"]
        apres = _attendre_fin(client, reponse.json()["id"])
        assert apres["result"]["status"] == "success"
        assert apres["plan"]["actions"][0]["object_id"] == "rouge_grand"
        assert apres["journal"][:avant["next"]] == avant["journal"]
        assert [a[0] for a in fabrique.clients[0].appels if a[0].startswith("move_")] == [
        "move_pose", "move_gripper", "move_pose", "move_gripper", "move_pose",
        "move_pose", "move_pose", "move_gripper", "move_pose", "move_pose", "move_joints",
    ]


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
        assert "arrêt d'urgence" in fin["messages"][-1]["text"]
        assert len(fin["messages"]) == 4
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
    app = create_app(observer_factory=lambda api: StaticSceneObserver(SCENE), modeles_factory=list)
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


OBJECTIF_JSON = json.dumps({
    "instruction": {
        "action": "move_object", "object": {"color": "blue"}, "destination": {"color": "blue"},
    },
    "pourquoi": "Le plateau bleu est demandé explicitement.",
})


class ModeleTexte:
    def __init__(self, *reponses):
        self.reponses = iter(reponses)
        self.appels = []

    def complete(self, messages):
        assert all(set(message) == {"role", "content"} for message in messages)
        assert all(message["role"] in {"system", "user", "assistant"} for message in messages)
        self.appels.append(messages)
        return next(self.reponses)


def test_comprehension_precede_le_plan_et_les_mouvements():
    modele = ModeleTexte(OBJECTIF_JSON)
    client, fabrique = _client(modeles_factory=lambda: [("oreus", modele)])
    with client:
        etat = _attendre_fin(client, _lancer(client, "Amène le bleu à bon port."))
        assert etat["result"]["status"] == "success"
        assert etat["plan"]["actions"][0]["object_id"] == "bleu"
        assert etat["fournisseur"] == "oreus"
        textes = [
            "Je vois trois cubes et un plateau.",
            "Oreus · Déposer le cube bleu sur le plateau bleu. Le plateau bleu est demandé explicitement.",
            "Je me positionne au-dessus du petit cube bleu.",
            "Je me dirige vers le plateau bleu.",
            "Je suis au-dessus du plateau bleu. Je vais déposer le cube.",
            "Je dégage la vue pour vérifier le résultat.",
            "Mission réussie ! Le cube bleu est sur le plateau bleu.",
        ]
        assert etat["messages"] == [{"index": i, "text": t} for i, t in enumerate(textes)]
        assert etat["messages_next"] == len(textes)
        assert _etat(client, messages_since=3)["messages"] == etat["messages"][3:]
        assert _etat(client, messages_since=len(textes))["messages"] == []
    noms = [ligne["name"] for ligne in etat["journal"]]
    assert noms[:3] == ["observe_scene", "appel_llm", "robot_step"]
    assert noms.count("move_robot") == 1
    assert noms[-1] == "verify_result"
    assert len(modele.appels) == 1
    assert any(appel[0] == "move_gripper" for appel in fabrique.clients[0].appels)


def test_oreus_et_gemini_invalides_basculent_sur_les_regles_locales():
    # Réponse sans JSON : même demande renvoyée. JSON invalide : une correction, puis abandon.
    oreus = ModeleTexte("Model provider request failed", '{"plan_id": "inventé"}', '{"plan_id": "encore"}')
    gemini = ModeleTexte("quota dépassé", "{}", "{}")
    client, fabrique = _client(modeles_factory=lambda: [("oreus", oreus), ("gemini", gemini)])
    with client:
        etat = _attendre_fin(client, _lancer(client))
    assert etat["fournisseur"] == "local"
    assert etat["result"]["status"] == "success"
    appels = [ligne for ligne in etat["journal"] if ligne["name"] == "appel_llm"]
    assert [ligne["arguments"]["fournisseur"] for ligne in appels] == ["oreus"] * 3 + ["gemini"] * 3
    assert all(ligne["error"] and ligne["arguments"]["duree_ms"] >= 0 for ligne in appels)
    assert any(appel[0] == "move_gripper" for appel in fabrique.clients[0].appels)


def test_question_du_modele_puis_reponse_en_contexte():
    modele = ModeleTexte('{"question": "Sur quel plateau ?"}', OBJECTIF_JSON)
    client, fabrique = _client(modeles_factory=lambda: [("gemini", modele)])
    with client:
        etat = _attendre_fin(client, _lancer(client, "Dépose le cube bleu."))
        assert etat["result"]["clarification_question"] == "Sur quel plateau ?"
        assert fabrique.clients[0].appels == []
        reponse = client.post("/ui/answer", json={"text": "Sur le bleu."})
        assert reponse.status_code == 202
        etat = _attendre_fin(client, reponse.json()["id"])
        assert etat["result"]["status"] == "success"
        assert etat["fournisseur"] == "gemini"
        assert etat["messages_next"] == 8
        assert all("Sur quel plateau ?" not in m["text"] for m in etat["messages"])
    assert modele.appels[1][1:] == [
        {"role": "user", "content": "Dépose le cube bleu."},
        {"role": "assistant", "content": "Sur quel plateau ?"},
        {"role": "user", "content": "Sur le bleu."},
    ]


def test_rangement_sans_regles_demande_une_precision_meme_en_local():
    client, fabrique = _client()
    with client:
        etat = _attendre_fin(client, _lancer(client, "Exécute le rangement ; si la consigne est ambiguë, demande une précision avant d’agir."))
        assert etat["result"]["status"] == "clarification_needed"
        assert fabrique.clients[0].appels == []
        reponse = client.post("/ui/answer", json={"text": CONSIGNE})
        etat = _attendre_fin(client, reponse.json()["id"])
        assert etat["result"]["status"] == "success"


def test_objectif_du_modele_reste_soumis_a_la_verification_d_ambiguite():
    donnees = json.loads(OBJECTIF_JSON)
    donnees["instruction"]["object"]["color"] = "red"
    modele = ModeleTexte(json.dumps(donnees))
    client, fabrique = _client(modeles_factory=lambda: [("oreus", modele)])
    with client:
        etat = _attendre_fin(client, _lancer(client))
        assert etat["result"]["status"] == "clarification_needed"
        assert "deux cubes rouges" in etat["result"]["clarification_question"]
        assert fabrique.clients[0].appels == []
        reponse = client.post("/ui/answer", json={"text": "le grand"})
        etat = _attendre_fin(client, reponse.json()["id"])
        assert etat["plan"]["actions"][0]["object_id"] == "rouge_grand"
        assert etat["result"]["status"] == "success"
    assert len(modele.appels) == 1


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
    app = create_app(api_factory=fabrique, modeles_factory=list)
    with TestClient(app) as client:
        assert _attendre_fin(client, _lancer(client))["scene"] == SCENE.model_dump(mode="json")
    assert all(appel[0] != "get_image" for appel in fabrique.clients[0].appels)


def test_observation_camera_meme_sans_calibration(monkeypatch):
    def calibration_absente():
        raise FileNotFoundError("Calibration absente.")

    monkeypatch.delenv("SCENE_FILE", raising=False)
    monkeypatch.setattr(calibration, "load_calibration", calibration_absente)
    fabrique = FabriqueClients()
    app = create_app(api_factory=fabrique, modeles_factory=list)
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
            assert pendant["messages"][-1]["text"] == "Je me positionne au-dessus du petit cube bleu."
            assert _etat(client, messages_since=pendant["messages_next"])["messages"] == []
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


def _lire_jsonl(chemin):
    return [json.loads(ligne) for ligne in chemin.read_text(encoding="utf-8").splitlines()]


def test_journal_mission_synthese_et_telechargement(tmp_path, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    monkeypatch.setenv("LOG_IMAGES", "1")
    monkeypatch.setattr(FauxClient, "get_state", lambda api: {
        "joints": {"data": {"shoulder_pan": 30}}, "pose": {"data": {"z": 0.12}},
    })
    modele = ModeleTexte(OBJECTIF_JSON)
    modele.tokens = {"total_tokens": 23}
    client, fabrique = _client(modeles_factory=lambda: [("oreus", modele)])
    with client:
        assert client.post("/ui/scenario/S1", json={"seed": 3}).status_code == 200
        identifiant = _lancer(client, "Amène le bleu à bon port.")
        etat = _attendre_fin(client, identifiant)
        fichier, = (tmp_path / "missions").glob("*.jsonl")
        assert fichier.name.endswith(f"_S1_seed3_{identifiant}.jsonl")
        lignes = _lire_jsonl(fichier)
        assert lignes[0]["type"] == "debut"
        assert lignes[0]["consigne"] == "Amène le bleu à bon port."
        assert lignes[0]["mission_id"] == identifiant
        assert [ligne for ligne in lignes if "name" in ligne] == etat["journal"]
        assert [ligne["message"] for ligne in lignes if ligne.get("type") == "message"] == etat["messages"]
        assert any(ligne.get("type") == "reponse_llm" and ligne["texte"] == OBJECTIF_JSON for ligne in lignes)
        comprehension, = [ligne for ligne in lignes if ligne.get("type") == "comprehension"]
        assert comprehension["fournisseur"] == "oreus"
        assert comprehension["objectif"]["action"] == "move_object"
        assert comprehension["justification"]
        plan, = [ligne for ligne in lignes if ligne.get("type") == "plan"]
        assert plan["plan"] == etat["plan"]
        etats = [ligne for ligne in lignes if ligne.get("type") == "etat_bras"]
        assert [ligne["moment"] for ligne in etats] == ["avant", "apres"]
        assert all(ligne["pose"] == {"z": 0.12} for ligne in etats)
        assert all(ligne["articulations"][0]["value"] == pytest.approx(math.pi / 6) for ligne in etats)
        assert lignes[-1] == {"type": "resultat", "resultat": etat["result"]}
        assert all(fichier.with_name(f"{fichier.stem}_{moment}.png").read_bytes().startswith(b"\x89PNG")
                   for moment in ("avant", "apres"))
        assert ("get_image", "top_rgb") not in fabrique.clients[0].appels

        synthese, = _lire_jsonl(tmp_path / "missions.jsonl")
        assert synthese == {
            **{cle: lignes[0][cle] for cle in ("date", "scenario", "seed", "consigne", "reponse", "mission_id")},
            "fournisseur": "oreus", "statut": "success", "tentatives": 1, "derniere_erreur": None,
            "duree_s": synthese["duree_s"], "tokens_totaux": 23, "echecs_robot": 0,
            "etapes_robot": sum(ligne["name"] == "robot_step" and "start" not in ligne["arguments"]
                                for ligne in etat["journal"]),
            "fichier": str(fichier.relative_to(tmp_path)),
        }
        assert synthese["duree_s"] >= 0 and synthese["etapes_robot"] > 0
        assert _lire_jsonl(tmp_path / "evenements.jsonl")[0]["type"] == "chargement_scenario"

    # Le téléchargement reste disponible après une relance du backend.
    autre_client, _ = _client()
    with autre_client:
        telechargement = autre_client.get(f"/ui/log/{identifiant}", headers={"Origin": ORIGINE})
        assert telechargement.status_code == 200
        assert telechargement.content == fichier.read_bytes()
        assert telechargement.headers["access-control-allow-origin"] == ORIGINE
        assert telechargement.headers["content-disposition"] == f'attachment; filename="{fichier.name}"'
        _verifier_erreur(autre_client.get("/ui/log/" + "0" * 32), 404)


def test_journal_incremental_arret_et_chargement_pendant_la_mission(tmp_path, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    client, fabrique = _client()
    robot = fabrique.clients[0]
    robot.bloquer_mouvement = True
    with client:
        identifiant = _lancer(client)
        try:
            assert robot.mouvement_commence.wait(5)
            fichier, = (tmp_path / "missions").glob("*.jsonl")
            avant = _lire_jsonl(fichier)
            assert avant[-1]["message"] == _etat(client)["messages"][-1]
            assert avant[-2]["name"] == "robot_step"
            assert "start" not in avant[-2]["arguments"]
            assert not (tmp_path / "missions.jsonl").exists()
            assert client.get(f"/ui/log/{identifiant}").content == fichier.read_bytes()
            _verifier_erreur(client.post("/ui/scenario/S2", json={"seed": 4}), 409)
            assert client.post("/ui/stop").json() == {"stopped": True}
            evenements = _lire_jsonl(tmp_path / "evenements.jsonl")
            assert [ligne["type"] for ligne in evenements] == ["chargement_scenario", "arret_urgence"]
            assert all(ligne["mission_id"] == identifiant for ligne in evenements)
            assert _lire_jsonl(fichier) == avant + evenements
        finally:
            robot.mouvement_libere.set()

        # Le résultat est persisté même sans interrogation de /ui/state.
        limite = time.monotonic() + 5
        synthese = tmp_path / "missions.jsonl"
        while time.monotonic() < limite and (not synthese.exists() or not synthese.stat().st_size):
            time.sleep(0.005)
        assert _lire_jsonl(synthese)[0]["statut"] == "failure"
        assert _attendre_fin(client, identifiant)["result"]["status"] == "failure"


def test_journal_desactive_par_log_dir_vide(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LOG_IMAGES", "1")
    client, fabrique = _client()
    with client:
        identifiant = _lancer(client)
        assert _attendre_fin(client, identifiant)["result"]["status"] == "success"
        assert client.post("/ui/stop").status_code == 200
        _verifier_erreur(client.get(f"/ui/log/{identifiant}"), 404)
    assert list(tmp_path.iterdir()) == []
    assert not any(appel[0] == "get_image" for api in fabrique.clients for appel in api.appels)


def test_erreur_ecriture_journal_ne_casse_pas_la_mission(tmp_path, monkeypatch, caplog):
    fichier = tmp_path / "bloque"
    fichier.touch()
    monkeypatch.setenv("LOG_DIR", str(fichier))
    client, _ = _client()
    with client:
        identifiant = _lancer(client)
        assert _attendre_fin(client, identifiant)["result"]["status"] == "success"
        assert client.post("/ui/stop").status_code == 200
        _verifier_erreur(client.get(f"/ui/log/{identifiant}"), 404)
    assert sum("Journal des missions indisponible" in ligne.message for ligne in caplog.records) == 1


def test_erreur_image_facultative_ne_casse_pas_la_mission(tmp_path, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    monkeypatch.setenv("LOG_IMAGES", "1")

    def image_indisponible(api, vue):
        raise SandboxError("Caméra indisponible.")

    monkeypatch.setattr(FauxClient, "get_image", image_indisponible)
    client, _ = _client()
    with client:
        assert _attendre_fin(client, _lancer(client))["result"]["status"] == "success"
    assert list((tmp_path / "missions").glob("*.png")) == []


def test_reponse_a_une_precision_dans_un_journal_distinct(tmp_path, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    client, _ = _client()
    with client:
        avant = _attendre_fin(client, _lancer(client, CONSIGNE_AMBIGUE))
        reponse = client.post("/ui/answer", json={"text": "le grand"})
        assert reponse.status_code == 202
        apres = _attendre_fin(client, reponse.json()["id"])

    premiere, seconde = _lire_jsonl(tmp_path / "missions.jsonl")
    assert premiere["statut"] == "clarification_needed"
    assert seconde["statut"] == "success"
    lignes = _lire_jsonl(tmp_path / seconde["fichier"])
    assert lignes[0]["reponse"] == "le grand"
    assert lignes[0]["consigne"] == seconde["consigne"] == CONSIGNE_AMBIGUE
    assert [ligne for ligne in lignes if "name" in ligne] == apres["journal"][avant["next"]:]


def _conversation(phrase=CONSIGNE, **options):
    client, _ = _client(**options)
    with client:
        etat = _attendre_fin(client, _lancer(client, phrase))
        return [m["text"] for m in etat["messages"]]


def test_chat_saisie_seule():
    textes = _conversation("Prends le cube bleu.")
    assert len(textes) == 5
    assert "plateau" not in " ".join(textes).lower()
    assert textes[-1] == "Mission réussie ! Le cube bleu est dans la pince."


@pytest.mark.parametrize("reussite,vide", [(True, True), (False, True), (False, False)])
def test_chat_reprise_de_prise(reussite, vide):
    raison = "la pince a atteint sa consigne de fermeture" if vide else "caméra indisponible SECRET"
    checks = iter([Check(False, raison), Check(reussite, raison)])
    textes = _conversation(grasp_check_factory=lambda api, obs: lambda action, scene: next(checks))
    echec = "La pince s’est refermée à vide." if vide else "Je ne peux pas confirmer la prise."
    assert textes[3:5] == [echec, "Je retente la saisie."]
    assert textes.count("Je retente la saisie.") == 1
    assert "SECRET" not in " ".join(textes)
    if reussite:
        assert textes[5] == "La prise a été confirmée. Je me dirige vers le plateau bleu."
        assert textes[-1].startswith("Mission réussie")
    else:
        assert textes[5:] == [echec, "J’arrête la mission après cet échec."]


def test_chat_tri(monkeypatch):
    scene = SCENE.model_copy(deep=True)
    rouge = scene.platforms[0].model_copy(deep=True)
    rouge.id, rouge.color, rouge.position.y = "rouge", "red", -0.15
    scene.platforms.append(rouge)

    # Le tri réobserve après chaque cube : chaque objet déplacé arrive à son dépôt.
    def poser(agent, plan):
        publier(agent, plan)
        for action in plan.actions:
            objet = next(o for o in scene.objects if o.id == action.object_id)
            depot = next(w.position for w in action.waypoints if w.label == "dépôt")
            objet.position.x, objet.position.y, objet.on_tray = depot.x, depot.y, action.destination_id

    class Photos:
        def observe(self):
            return scene.model_copy(deep=True)

    publier = ui_server._AgentInterface._publier_plan_execute
    monkeypatch.setattr(ui_server._AgentInterface, "_publier_plan_execute", poser)
    textes = _conversation("Range tous les cubes sur les plateaux de même couleur.",
                           observer_factory=lambda api: Photos())
    assert textes[0] == "Je vois trois cubes et deux plateaux."
    assert [t[:12] for t in textes if t.startswith("Cube")] == [f"Cube {i} sur 3" for i in range(1, 4)]
    assert sum("Mission réussie" in t for t in textes) == 1
    assert textes[-1] == "Mission réussie ! Le tri est conforme aux consignes."


def test_chat_balle():
    scene = SCENE.model_copy(deep=True)
    scene.objects[0].type = "ball"
    textes = _conversation("Dépose la balle bleue sur le plateau bleu.",
                           observer_factory=lambda api: StaticSceneObserver(scene))
    assert textes[0] == "Je vois deux cubes, une balle et un plateau."
    assert textes[2] == "Je me positionne au-dessus de la petite balle bleue."
    assert textes[-1] == "Mission réussie ! La balle bleue est sur le plateau bleu."


def test_chat_hors_de_portee():
    scene = SCENE.model_copy(deep=True)
    scene.objects[0].position.x = 0.9
    textes = _conversation(observer_factory=lambda api: StaticSceneObserver(scene))
    assert len(textes) == 3
    assert "hors de portée" in textes[-1]


def test_chat_transport_refuse(monkeypatch):
    def mouvement(api, x, y, z, wait=True):
        if y > 0.08:
            raise SandboxError("SECRET")

    monkeypatch.setattr(FauxClient, "move_pose", mouvement)
    textes = _conversation()
    assert "Le mouvement n’a pas pu aboutir." in textes
    for interdit in ("SECRET", "Je suis au-dessus", "Je dégage", "Mission réussie"):
        assert interdit not in " ".join(textes)


def test_chat_depot_non_confirme():
    from verification import SceneVerifier

    textes = _conversation(verifier_factory=SceneVerifier)
    assert "Je dégage la vue pour vérifier le résultat." in textes
    assert not any("Mission réussie" in t for t in textes)
    assert "pas pu confirmer" in textes[-1]
