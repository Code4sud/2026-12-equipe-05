"""Tests de l'agent (issue #8).

Aucun appel réseau, aucune sandbox : un faux client qui enregistre les
appels, une scène fictive et des modèles à réponses figées.
"""

from __future__ import annotations

import pytest

from agent.agent import (
    TOOL_NAMES,
    TOOL_SCHEMAS,
    Agent,
    AgentError,
    ToolCall,
    ToolRefused,
    process_instruction,
    run_agent,
)
from agent.models import MissionResult, Scene
from agent.perception import AlwaysSuccessVerifier, StaticSceneObserver
from agent.oreus import OreusError, OreusToolModel, chat_completions_url, make_model
from config.settings import GRIPPER_GRASP, GRIPPER_OPEN, MAX_ATTEMPTS
from robot.robot_api import MotionFailedError, SandboxError

pytestmark = pytest.mark.usefixtures("mode_pose")


# --- doublures ----------------------------------------------------------------


class FakeApi:
    """Faux SandboxClient : enregistre les commandes, peut échouer au mouvement."""

    def __init__(self, fail_with: Exception | None = None):
        self.calls: list[tuple] = []
        self.fail_with = fail_with

    @property
    def stops(self) -> int:
        return len([c for c in self.calls if c[0] == "stop"])

    @property
    def motions(self) -> list[tuple]:
        return [c for c in self.calls if c[0] in ("move_pose", "move_gripper", "move_joints")]

    @property
    def gripper_values(self) -> list[float]:
        return [c[1]["gripper"] for c in self.calls if c[0] == "move_gripper"]

    def move_pose(self, x: float, y: float, z: float, wait: bool = True) -> dict:
        self.calls.append(("move_pose", {"x": x, "y": y, "z": z}))
        if self.fail_with:
            raise self.fail_with
        return {"success": True}

    def move_gripper(self, gripper: float, wait: bool = True) -> dict:
        self.calls.append(("move_gripper", {"gripper": gripper}))
        if self.fail_with:
            raise self.fail_with
        return {"success": True}

    def move_joints(self, wait: bool = True, **targets: float) -> dict:
        self.calls.append(("move_joints", targets))
        if self.fail_with:
            raise self.fail_with
        return {"success": True}

    def stop(self) -> None:
        self.calls.append(("stop", {}))


class FailingVerifier:
    """Vérificateur qui déclare l'échec, pour tester le replan."""

    def __init__(self):
        self.calls = 0

    def verify(self, instruction, scene, **_context) -> MissionResult:
        self.calls += 1
        return MissionResult(
            status="failure",
            attempts=self.calls,
            last_error="cube hors du plateau",
            explanation="Le cube n'est pas sur le plateau.",
        )


class ScriptedModel:
    """Faux modèle à appels d'outils, à réponses figées."""

    def __init__(self, decisions: list[ToolCall | str]):
        self._decisions = list(decisions)
        self.seen_history: list[list] = []
        self.seen_tools: list | None = None

    def next_step(self, history, tools):
        self.seen_history.append(list(history))
        self.seen_tools = tools
        if not self._decisions:
            return "Terminé."
        return self._decisions.pop(0)


def cube(id, color, size="small", x=0.2, y=0.0) -> dict:
    return {
        "id": id,
        "type": "cube",
        "color": color,
        "size": size,
        "position": {"x": x, "y": y, "z": 0.0},
    }


def tray(id, color, x=0.25, y=0.15) -> dict:
    return {"id": id, "color": color, "position": {"x": x, "y": y}}


# Scène fictive de type S1 : trois petits cubes et un plateau bleu.
S1 = Scene.model_validate(
    {
        "objects": [
            cube("c_red", "red", y=0.10),
            cube("c_blue", "blue", y=0.0),
            cube("c_yellow", "yellow", y=-0.10),
        ],
        "platforms": [tray("t_blue", "blue")],
    }
)

# Deux cubes rouges, un petit et un grand : la cible n'est pas départagée.
AMBIGUOUS = Scene.model_validate(
    {
        "objects": [
            cube("r_small", "red", "small", y=0.05),
            cube("r_large", "red", "large", y=-0.05),
        ],
        "platforms": [tray("t_blue", "blue")],
    }
)


def make_agent(scene: Scene = S1, api: FakeApi | None = None, verifier=None) -> Agent:
    return Agent(
        api=api or FakeApi(),
        observer=StaticSceneObserver(scene),
        verifier=verifier or AlwaysSuccessVerifier(),
    )


# --- mission S1 ---------------------------------------------------------------


def test_s1_un_seul_plan_execute_pick_puis_place():
    api = FakeApi()
    agent = make_agent(api=api)

    result = process_instruction("Dépose le cube bleu sur le plateau bleu", agent)

    assert result.status == "success"
    assert result.attempts == 1
    moves = [entry for entry in agent.journal if entry.name == "move_robot"]
    assert len(moves) == 1, "exactement un plan doit être exécuté"
    assert moves[0].result["steps"] == ["pick", "place"]
    # La pince s'ouvre avant la descente, se ferme pour saisir, puis s'ouvre pour déposer : pick avant place.
    assert api.gripper_values == [GRIPPER_OPEN, GRIPPER_GRASP, GRIPPER_OPEN]
    assert api.stops == 0


def test_s1_le_journal_horodate_chaque_appel():
    agent = make_agent()
    process_instruction("Dépose le cube bleu sur le plateau bleu", agent)

    names = [entry.name for entry in agent.journal if entry.name != "robot_step"]
    assert names == ["observe_scene", "move_robot", "observe_scene", "verify_result"]
    assert [entry.index for entry in agent.journal] == list(range(len(agent.journal)))
    assert all(entry.at and entry.timestamp > 0 for entry in agent.journal)
    assert agent.journal[-1].result["status"] == "success"
    assert agent.motion_calls()[0].error is None


def test_le_modele_ne_voit_ni_url_ni_http():
    agent = make_agent()
    process_instruction("Dépose le cube bleu sur le plateau bleu", agent)

    seen = str(agent.journal_dicts()).lower()
    for interdit in ("http://", "https://", "base_url", "move/pose", "requests"):
        assert interdit not in seen


def test_verify_result_utilise_le_verificateur_injecte():
    verifier = FailingVerifier()
    api = FakeApi()
    agent = make_agent(api=api, verifier=verifier)

    result = process_instruction("Dépose le cube bleu sur le plateau bleu", agent)

    assert result.status == "failure"
    assert result.attempts == MAX_ATTEMPTS
    assert verifier.calls == MAX_ATTEMPTS
    assert "cube hors du plateau" in (result.last_error or "")


# --- ambiguïté ----------------------------------------------------------------


def test_deux_cubes_rouges_demande_une_precision_sans_mouvoir():
    api = FakeApi()
    agent = make_agent(scene=AMBIGUOUS, api=api)

    result = process_instruction("Dépose le cube rouge sur le plateau bleu", agent)

    assert result.status == "clarification_needed"
    assert result.attempts == 0
    assert "deux cubes rouges" in (result.clarification_question or "")
    assert agent.motion_calls() == [], "aucun ordre de mouvement dans le journal"
    assert api.motions == [], "aucun appel de mouvement à la sandbox"
    assert agent.memory.waiting_for_clarification


def test_la_question_rest_en_memoire_de_conversation():
    agent = make_agent(scene=AMBIGUOUS)
    process_instruction("Dépose le cube rouge sur le plateau bleu", agent)

    roles = [(turn.role, turn.text) for turn in agent.memory.turns]
    assert roles[0][0] == "user"
    assert "deux cubes rouges" in roles[-1][1]


# --- échec du contrôleur ------------------------------------------------------


def test_echec_controleur_arret_d_urgence_puis_echec_explicite():
    api = FakeApi(fail_with=MotionFailedError(status="aborted", error_message="MoveIt failed"))
    agent = make_agent(api=api)

    result = process_instruction("Dépose le cube bleu sur le plateau bleu", agent)

    assert result.status == "failure"
    assert result.attempts == MAX_ATTEMPTS
    assert "MoveIt failed" in (result.last_error or "")
    assert api.stops >= MAX_ATTEMPTS, "emergency_stop sur chaque échec"
    refused = [entry for entry in agent.journal if entry.error and entry.name != "robot_step"]
    assert refused and all("échec du contrôleur" in (entry.error or "") for entry in refused)
    echecs = [entry for entry in agent.journal if entry.name == "robot_step" and entry.error]
    assert echecs
    for etape in echecs:
        debut = agent.journal[etape.arguments["start"]]
        assert debut.name == "robot_step"
        assert debut.arguments["step"] == etape.arguments["step"]
        assert "MoveIt failed" in etape.error


def test_une_nouvelle_tentative_est_tentee_apres_un_echec():
    api = FakeApi(fail_with=MotionFailedError(status="aborted", error_message="MoveIt failed"))
    agent = make_agent(api=api)
    process_instruction("Dépose le cube bleu sur le plateau bleu", agent)

    observations = [entry for entry in agent.journal if entry.name == "observe_scene"]
    assert len(observations) == MAX_ATTEMPTS, "une nouvelle observation par tentative"


class FlakyObserver:
    """Caméra qui échoue aux lectures indiquées (1 = première) et note l'état du bras."""

    def __init__(self, api: FakeApi, fail_on=(), scene: Scene = S1):
        self.api, self.fail_on, self.scene = api, set(fail_on), scene
        self.calls = 0
        self.last_motion: list[str | None] = []

    def observe(self) -> Scene:
        self.calls += 1
        self.last_motion.append(self.api.motions[-1][0] if self.api.motions else None)
        if self.calls in self.fail_on:
            raise SandboxError("GET /image/top/rgb -> HTTP 500")
        return self.scene


def test_le_bras_quitte_l_image_apres_chaque_mouvement():
    api = FakeApi()
    observer = FlakyObserver(api)
    agent = Agent(api=api, observer=observer, verifier=FailingVerifier())

    process_instruction("Dépose le cube bleu sur le plateau bleu", agent)

    # Aucun ordre avant la première photo (règle de S9), bras tourné avant les autres.
    assert observer.last_motion[0] is None
    assert len(observer.last_motion) > 2
    assert set(observer.last_motion[1:]) == {"move_joints"}


def test_le_bras_est_degage_apres_un_echec_de_mouvement():
    class FailsOnce(FakeApi):
        def move_pose(self, x, y, z, wait=True):
            super().move_pose(x, y, z)
            if len(self.motions) == 3:  # descente vers le cube
                raise MotionFailedError(status="aborted", error_message="MoveIt failed")

    api = FailsOnce()
    observer = FlakyObserver(api)
    agent = Agent(api=api, observer=observer, verifier=AlwaysSuccessVerifier())

    result = process_instruction("Dépose le cube bleu sur le plateau bleu", agent)

    assert (result.status, result.attempts) == ("success", 2)
    assert observer.last_motion == [None, "move_joints", "move_joints"]


@pytest.mark.parametrize("fail_on", [(1,), (2,)])
def test_une_erreur_de_camera_passagere_est_relue(fail_on):
    api = FakeApi()
    agent = Agent(api=api, observer=FlakyObserver(api, fail_on), verifier=AlwaysSuccessVerifier())
    result = process_instruction("Dépose le cube bleu sur le plateau bleu", agent)
    assert (result.status, result.attempts) == ("success", 1)


@pytest.mark.parametrize("run", [process_instruction, run_agent])
@pytest.mark.parametrize("first_failure", [1, 2])
def test_une_camera_en_panne_donne_un_echec_explicite(run, first_failure):
    api = FakeApi()
    observer = FlakyObserver(api, range(first_failure, 100))
    agent = Agent(api=api, observer=observer, verifier=AlwaysSuccessVerifier())
    result = run("Dépose le cube bleu sur le plateau bleu", agent)
    assert result.status == "failure"
    assert "observation impossible" in result.last_error


# --- outils refusés -----------------------------------------------------------


def test_outil_inconnu_refuse_et_journalise():
    api = FakeApi()
    agent = make_agent(api=api)
    model = ScriptedModel(
        [
            ToolCall(name="reset_world"),
            ToolCall(name="get_image", arguments={"view": "top_rgb"}),
            "J'ai fini.",
        ]
    )

    result = run_agent("Dépose le cube bleu sur le plateau bleu", agent, model=model)

    assert result.status == "failure"
    assert api.calls == [], "un outil inconnu ne doit rien envoyer à la sandbox"
    errors = [entry for entry in agent.journal if entry.error]
    assert [entry.name for entry in errors] == ["reset_world", "get_image"]
    assert "outil inconnu" in errors[0].error


def test_coordonnees_libres_refusees_sur_move_robot():
    api = FakeApi()
    agent = make_agent(api=api)
    model = ScriptedModel(
        [
            ToolCall(name="move_robot", arguments={"x": 0.4, "y": 0.4, "z": 0.9}),
            ToolCall(name="move_robot", arguments={"pose": [0.1, 0.1, 0.1]}),
            "J'ai fini.",
        ]
    )

    result = run_agent("Dépose le cube bleu sur le plateau bleu", agent, model=model)

    assert result.status == "failure"
    assert api.motions == [], "une pose libre inventée par le modèle n'atteint pas la sandbox"
    errors = [entry for entry in agent.journal if entry.error]
    assert len(errors) == 2
    assert "argument refusé" in errors[0].error


def test_angle_de_pince_refuse():
    api = FakeApi()
    agent = make_agent(api=api)
    model = ScriptedModel(
        [
            ToolCall(name="control_gripper", arguments={"state": 45}),
            ToolCall(name="control_gripper", arguments={"angle": 45}),
            "J'ai fini.",
        ]
    )

    run_agent("Dépose le cube bleu sur le plateau bleu", agent, model=model)

    assert api.gripper_values == []
    errors = [entry.error for entry in agent.journal if entry.error]
    assert len(errors) == 2


def test_control_gripper_accepte_un_etat():
    api = FakeApi()
    agent = make_agent(api=api)

    assert agent.call_tool("control_gripper", {"state": "open"}) == {"state": "open"}
    assert api.gripper_values == [GRIPPER_OPEN]
    agent.call_tool("control_gripper", {"state": "closed"})
    assert api.gripper_values == [GRIPPER_OPEN, GRIPPER_GRASP]


def test_plan_fourni_par_le_modele_est_refuse():
    api = FakeApi()
    agent = make_agent(api=api)
    agent.call_tool("observe_scene")
    bogus = {
        "actions": [
            {
                "object_id": "c_blue",
                "destination_id": "t_blue",
                "steps": ["approach_object"],
                "waypoints": [
                    {"label": "ailleurs", "position": {"x": 0.2, "y": 0.2, "z": 0.2}}
                ],
            }
        ]
    }

    with pytest.raises(AgentError, match="non autorisés"):
        agent.call_tool("move_robot", {"plan": bogus})
    assert api.motions == []


# --- boucle avec modèle -------------------------------------------------------


def test_run_agent_enchaine_les_outils_demandes():
    api = FakeApi()
    agent = make_agent(api=api)
    model = ScriptedModel(
        [
            ToolCall(name="detect_objects"),
            ToolCall(name="move_robot"),
            ToolCall(name="verify_result"),
        ]
    )

    result = run_agent("Dépose le cube bleu sur le plateau bleu", agent, model=model)

    assert result.status == "success"
    assert [entry.name for entry in agent.journal if entry.name != "robot_step"] == [
        "observe_scene",
        "detect_objects",
        "move_robot",
        "observe_scene",
        "verify_result",
    ]
    assert model.seen_tools == []


def test_run_agent_sans_modele_utilise_le_repli():
    api = FakeApi()
    agent = make_agent(api=api)

    result = run_agent("Dépose le cube bleu sur le plateau bleu", agent)

    assert result.status == "success"
    assert api.gripper_values == [GRIPPER_OPEN, GRIPPER_GRASP, GRIPPER_OPEN]


def test_ambiguite_coupe_la_boucle_modele():
    api = FakeApi()
    agent = make_agent(scene=AMBIGUOUS, api=api)
    model = ScriptedModel([ToolCall(name="move_robot")])

    result = run_agent("Dépose le cube rouge sur le plateau bleu", agent, model=model)

    assert result.status == "clarification_needed"
    assert result.attempts == 0
    assert api.motions == []
    assert model.seen_history == [], "le modèle n'est pas consulté avant la levée du doute"


# --- adaptateur Oreus (hors réseau) -------------------------------------------


class FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code
        self.text = "ok"

    def json(self) -> dict:
        return self._payload


class FakeSession:
    """Fausse session : enregistre la requête, renvoie une réponse figée."""

    def __init__(self, payload: dict):
        self.payload = payload
        self.requests: list[dict] = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.requests.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        return FakeResponse(self.payload)


def test_oreus_declare_les_six_outils_et_renvoie_l_appel():
    session = FakeSession(
        {
            "choices": [
                {"message": {
                    "content": "J’identifie les cubes.",
                    "tool_calls": [{"function": {"name": "detect_objects", "arguments": "{}"}}],
                }}
            ]
        }
    )
    model = OreusToolModel(base_url="https://app.oreus.ai", api_key="k", model="m", session=session)

    decision = model.next_step([{"role": "user", "content": "salut"}], TOOL_SCHEMAS)

    assert decision == ToolCall(name="detect_objects", content="J’identifie les cubes.")
    sent = session.requests[0]
    assert sent["url"] == "https://app.oreus.ai/api/v1/external/inference/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer k"
    declared = [t["function"]["name"] for t in sent["json"]["tools"]]
    assert declared == list(TOOL_NAMES)
    assert "base_url" not in str(sent["json"]).lower()


def test_oreus_message_final_quand_aucun_outil():
    session = FakeSession({"choices": [{"message": {"content": "Je demande une précision."}}]})
    model = OreusToolModel(base_url="https://modele.example/v1", model="m", session=session)

    assert model.next_step([], TOOL_SCHEMAS) == "Je demande une précision."


def test_oreus_arguments_invalides_ne_sont_pas_executes():
    session = FakeSession(
        {"choices": [{"message": {"tool_calls": [{"function": {"name": "move_robot", "arguments": "pas du JSON"}}]}}]}
    )
    model = OreusToolModel(base_url="https://app.oreus.ai", model="m", session=session)

    with pytest.raises(OreusError, match="illisibles"):
        model.next_step([], TOOL_SCHEMAS)


def test_oreus_prefixe_dinference_nest_pas_double():
    assert chat_completions_url("https://app.oreus.ai") == (
        "https://app.oreus.ai/api/v1/external/inference/chat/completions"
    )
    assert chat_completions_url("https://app.oreus.ai/api/v1/external/inference") == (
        "https://app.oreus.ai/api/v1/external/inference/chat/completions"
    )


def test_oreus_non_configure_retombe_sur_le_parseur_local():
    assert make_model() is None
    with pytest.raises(OreusError):
        OreusToolModel(base_url="", model="")

@pytest.mark.parametrize("outil", [None, "move_robot", "control_gripper"])
def test_cube_hors_de_portee_arrete_la_mission_sans_mouvement(outil):
    scene = Scene.model_validate({"objects": [cube("far", "blue", x=0.375, y=0.193)]})
    api = FakeApi()
    agent = make_agent(scene=scene, api=api)

    if outil is None:
        result = agent.process_instruction("Prends le cube bleu.")
    else:
        arguments = {"state": "open"} if outil == "control_gripper" else {}
        model = ScriptedModel([ToolCall(name=outil, arguments=arguments)])
        result = agent.run_agent("Prends le cube bleu.", model=model)

    assert result.status == "failure"
    assert result.attempts == 1
    assert "cube hors de portée" in result.last_error
    assert api.calls == []
    assert [entry.name for entry in agent.journal] == ["observe_scene", outil or "move_robot"]


def test_replan_interrompt_la_mission_si_le_cube_est_desormais_hors_de_portee():
    scene = Scene.model_validate({
        "objects": [cube("c_blue", "blue", x=0.375, y=0.193)],
        "platforms": [tray("t_blue", "blue")],
    })
    api = FakeApi()
    verifier = FailingVerifier()
    agent = Agent(
        api=api, observer=StaticSceneObserver(scene, repeat=[S1]), verifier=verifier,
    )

    result = agent.process_instruction("Dépose le cube bleu sur le plateau bleu.")

    assert result.attempts == 1
    assert "cube hors de portée" in result.last_error
    assert verifier.calls == 1
    assert sum(entry.name == "move_robot" for entry in agent.journal) == 1


def _a_moitie_cachee(scene: Scene, *, plateau: bool = True) -> Scene:
    copie = scene.model_copy(deep=True)
    (copie.platforms if plateau else copie.objects)[0].partial = True
    return copie


class VueGenee(FlakyObserver):
    """Le bras cache un élément jusqu'à son premier mouvement."""

    def observe(self) -> Scene:
        scene = super().observe()
        return scene if self.api.motions else _a_moitie_cachee(scene)


def test_le_bras_se_pousse_quand_il_cache_le_plateau():
    # S1 seed 1 depuis la page, 18 décembre : plateau à moitié sous le bras au
    # repos, trois photos identiques, puis échec sans un seul mouvement.
    api = FakeApi()
    observer = VueGenee(api)
    agent = Agent(api=api, observer=observer, verifier=AlwaysSuccessVerifier())

    result = process_instruction("Dépose le cube bleu sur le plateau bleu", agent)

    assert result.status == "success"
    assert result.attempts == 1
    assert observer.last_motion[:2] == [None, "move_joints"]


def test_une_vue_genee_ne_fait_pas_bouger_avant_une_question():
    api = FakeApi()
    agent = make_agent(scene=_a_moitie_cachee(AMBIGUOUS), api=api)

    result = process_instruction("Dépose le cube rouge sur le plateau bleu", agent)

    assert result.status == "clarification_needed"
    assert api.motions == []
