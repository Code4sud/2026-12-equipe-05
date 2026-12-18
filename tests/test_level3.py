"""S5 à S9 : critères d'acceptation des issues #13 et #14."""

import random
from pathlib import Path

import pytest

from agent.agent import MOTION_TOOLS, Agent, AgentError
from agent.models import Scene
from agent.nlp_parser import InstructionParseError, detect_ambiguity, parse_french
from agent.perception import StaticSceneObserver
from agent.planner import build_plan, sort_assignments
from agent.scenarios import PHRASES, format_journal, reset_sandbox, run_seed
from config import settings
from robot.robot_api import SandboxError
from scripts import essais, run_level3
from tests.test_scenarios import FakeRobot
from tests.test_sort import World, cube, run, scene
from verification import SceneVerifier, verify_mission
from vision.calibration import load_calibration
from vision.vision import decode_depth, decode_rgb, observe

FIXTURES = Path(__file__).parent / "fixtures" / "scenes"


def photo(name) -> Scene:
    """Scène enregistrée sur la sandbox, calibration du projet."""
    rgb = decode_rgb((FIXTURES / f"{name}_rgb.png").read_bytes())
    depth = decode_depth((FIXTURES / f"{name}_depth.png").read_bytes())
    return observe(rgb, depth, load_calibration())[0]


def ball(id, color, x, y):
    return {"id": id, "type": "ball", "color": color, "position": {"x": x, "y": y, "z": 0.0}}


def shuffled(original: Scene, seed: int) -> tuple[Scene, dict[str, str]]:
    """Même scène, ordre de détection et identifiants brouillés. Renvoie aussi nouveau → ancien."""
    objects = [obj.model_copy() for obj in original.objects]
    random.Random(seed).shuffle(objects)
    names = {f"objet_{i}": obj.id for i, obj in enumerate(objects)}
    renamed = [obj.model_copy(update={"id": f"objet_{i}"}) for i, obj in enumerate(objects)]
    return Scene(objects=renamed, platforms=original.platforms), names


# --- S5 -----------------------------------------------------------------------


def test_s5_picks_the_closest_blue_in_robot_metres():
    plan = build_plan(parse_french(PHRASES["S5"]), photo("S5"))
    [action] = plan.actions
    # À 9,9 cm du jaune ; les deux autres bleus sont à plus de 20 cm.
    assert action.object_id == "cube_blue_2"
    assert action.destination_id is None  # aucun plateau dans S5 : saisie seule


def verdict_s5(chosen=None, after=None):
    before = photo("S5")
    instruction = parse_french(PHRASES["S5"])
    plan = build_plan(instruction, before)
    if chosen:
        plan.actions[0].object_id = chosen
    target = plan.actions[0].object_id
    held = Scene(objects=[o for o in before.objects if o.id != target], platforms=[])
    return verify_mission(instruction, after or held, before=before, plan=plan)


def test_s5_criterion_is_checked_by_the_code():
    result, facts = verdict_s5()
    assert result.success
    assert facts["checks"][0]["distance_m"] == pytest.approx(0.099, abs=0.003)
    assert "est le plus près de cube_yellow_1 : 9.9 cm" in result.explanation


def test_s5_fails_on_the_wrong_blue_even_if_it_is_held():
    result, _ = verdict_s5(chosen="cube_blue_1")
    assert not result.success
    assert "cube_blue_2 était attendu" in result.last_error


def test_s5_fails_when_the_cube_stayed_on_the_table():
    result, _ = verdict_s5(after=photo("S5"))
    assert not result.success


# --- S6 -----------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(5))
def test_s6_rank_ignores_detection_order(seed):
    mixed, names = shuffled(photo("S6"), seed)
    [action] = build_plan(parse_french(PHRASES["S6"]), mixed).actions
    # De droite à gauche depuis le dernier jaune : bleus 4, 3, puis 2.
    assert names[action.object_id] == "cube_blue_2"


# --- S7 -----------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(5))
def test_s7_exception_wins_over_the_general_rule(seed):
    mixed, names = shuffled(photo("S7"), seed)
    assigned = {
        names[obj.id]: tray.color for obj, tray in sort_assignments(parse_french(PHRASES["S7"]), mixed)
    }
    assert assigned == {
        "cube_blue_3": "yellow",  # le plus à droite : l'exception
        "cube_blue_1": "blue", "cube_blue_2": "blue",
        "cube_red_1": "red", "cube_red_2": "red",
        "cube_yellow_1": "yellow", "cube_yellow_2": "yellow",
    }  # cube_red_3 est grand : aucune règle


def test_s7_mission_puts_the_rightmost_blue_on_yellow_and_says_so():
    # Le bleu de l'exception part du plateau bleu : il ne doit plus y être attendu.
    world = World([
        cube("cube_blue_1", "blue", y=0.05), cube("cube_blue_2", "blue", x=0.3, y=-0.05),
        cube("cube_red_1", "red", x=0.3, y=0.06), cube("cube_red_2", "red", "large", x=0.2, y=-0.08),
    ])
    result, agent, _ = run(PHRASES["S7"], world)
    assert result.success, result.explanation
    assert {m["object"]: m["destination"] for m in agent.moves} == {
        "cube_blue_1": "platform_blue_1", "cube_blue_2": "platform_yellow_1", "cube_red_1": "platform_red_1",
    }
    assert "petit cube bleu vu sur le plateau jaune" in result.explanation
    assert "hors des règles, non déplacé(s) par l'agent : grand cube rouge" in result.explanation


def test_s7_exception_without_any_matching_cube_is_asked():
    seen = scene([cube("cube_red_1", "red")])
    assert "bleu" in detect_ambiguity(parse_french(PHRASES["S7"]), seen).clarification_needed


# --- S8 -----------------------------------------------------------------------

S8_CUBES = [
    cube("cube_red_1", "red", y=0.06), cube("cube_red_2", "red", "large", x=0.3, y=0.06),
    cube("cube_blue_1", "blue", y=-0.03), cube("cube_yellow_1", "yellow", "large", x=0.3, y=-0.05),
]


@pytest.mark.parametrize(("phrase", "expected"), [
    ("Les cubes rouges vont sur le plateau bleu, les jaunes sur le rouge et les bleus sur le jaune.",
     {"cube_red_1": "blue", "cube_red_2": "blue", "cube_yellow_1": "red", "cube_blue_1": "yellow"}),
    ("Range les petits cubes rouges sur le plateau jaune et les grands sur le bleu, puis vérifie le résultat.",
     {"cube_red_1": "yellow", "cube_red_2": "blue", "cube_yellow_1": "blue"}),
    (PHRASES["S8"],
     {"cube_red_1": "red", "cube_red_2": "red", "cube_yellow_1": "yellow", "cube_blue_1": "blue"}),
])
def test_s8_rules_come_from_the_phrase(phrase, expected):
    assigned = sort_assignments(parse_french(phrase), scene(S8_CUBES))
    assert {obj.id: tray.color for obj, tray in assigned} == expected


def test_s8_ends_with_a_check_of_every_object_against_its_rule():
    phrase = "Les petits cubes rouges sur le plateau jaune et les grands sur le plateau bleu."
    result, agent, _ = run(phrase, World(S8_CUBES))
    assert result.success, result.explanation
    for seen in ("petit cube rouge vu sur le plateau jaune", "grand cube rouge vu sur le plateau bleu",
                 "grand cube jaune vu sur le plateau bleu",
                 "hors des règles, non déplacé(s) par l'agent : petit cube bleu"):
        assert seen in result.explanation
    assert agent.journal[-1].name == "verify_result"


def test_s8_corrects_only_the_missed_cube():
    result, agent, _ = run(PHRASES["S8"], World(S8_CUBES, miss={"cube_blue_1": 1}))
    assert result.success
    moved = [m["object"] for m in agent.moves]
    assert moved.count("cube_blue_1") == 2
    assert len(moved) == 5


def test_s8_attempts_are_capped():
    result, agent, _ = run(PHRASES["S8"], World(S8_CUBES, miss={"cube_blue_1": 99}))
    assert result.status == "failure"
    assert [m["object"] for m in agent.moves].count("cube_blue_1") == 3


def test_s8_contradictory_rules_are_asked_before_moving():
    result, _, robot = run("Les cubes rouges sur le plateau bleu et les grands cubes sur le plateau jaune.",
                           World(S8_CUBES))
    assert result.clarification_question == (
        "Deux règles se contredisent pour le grand cube rouge : plateau bleu ou jaune ?"
    )
    assert robot.calls == []


@pytest.mark.parametrize("phrase", [
    "Les rouges et les jaunes sur le plateau bleu.",
    "Les cubes rouges sur le plateau bleu sauf le grand.",
    "Les cubes rouges sur le plateau bleu, les petits restent où ils sont.",
])
def test_half_understood_rules_are_refused(phrase):
    with pytest.raises(InstructionParseError):
        parse_french(phrase)


def test_s1_phrase_is_still_a_single_move():
    assert parse_french(PHRASES["S1"]).action == "move_object"


# --- S9 -----------------------------------------------------------------------

S9_CUBES = [
    cube("cube_red_1", "red", y=0.05), cube("cube_blue_1", "blue", "large", x=0.2, y=-0.04),
    ball("ball_red_1", "red", 0.36, 0.08), ball("ball_blue_1", "blue", 0.22, -0.12),
]


def s9_agent(max_attempts=3):
    world, robot = World(S9_CUBES), FakeRobot()
    agent = Agent(api=robot, observer=world, verifier=SceneVerifier(), max_attempts=max_attempts)
    world.agent = agent
    return agent, robot


def test_s9_balls_are_seen_as_balls():
    for name, count in (("S9", 5), ("S9_seed7", 6)):
        kinds = [obj.type for obj in photo(name).objects]
        assert (kinds.count("ball"), kinds.count("cube")) == (2, count)


def test_s9_sends_no_move_before_the_answer_then_sorts_only_cubes():
    agent, robot = s9_agent()
    first = agent.process_instruction(PHRASES["S9"])
    assert first.status == "clarification_needed"
    assert robot.calls == []
    assert not any(entry.name in (*MOTION_TOOLS, "robot_step") for entry in agent.journal)

    result = agent.answer("Les cubes sur le plateau de leur couleur, laisse les balles en place.")
    assert result.success, result.explanation
    assert {m["object"] for m in agent.moves} == {"cube_red_1", "cube_blue_1"}
    assert "balle rouge, balle bleue" in result.explanation

    names = [entry.name for entry in agent.journal]
    moves = [i for i, name in enumerate(names) if name in (*MOTION_TOOLS, "robot_step")]
    assert names.index("ask_clarification") < names.index("user_answer") < min(moves)


def test_s9_trace_shows_question_answer_then_actions():
    agent, _ = s9_agent()
    agent.process_instruction(PHRASES["S9"])
    agent.answer("par couleur")
    lines = "\n".join(format_journal(agent))
    question, answer = lines.index("question : Quelles règles"), lines.index("réponse : par couleur")
    assert question < answer < lines.index("robot_step") < lines.index("verify_result")


def test_s9_unclear_answers_never_move_and_stop_after_the_cap():
    agent, robot = s9_agent()
    agent.process_instruction(PHRASES["S9"])
    assert agent.answer("euh").status == "clarification_needed"
    assert agent.answer("je ne sais pas").status == "clarification_needed"
    result = agent.answer("bof")
    assert result.status == "failure"
    assert "réponse incomprise 3 fois" in result.last_error
    assert robot.calls == []


def test_s9_several_matching_objects_are_asked_then_resolved():
    cubes = [cube("cube_red_1", "red", y=0.05), cube("cube_red_2", "red", "large", x=0.3, y=-0.05)]
    world, robot = World(cubes), FakeRobot()
    agent = Agent(api=robot, observer=StaticSceneObserver(scene(cubes)), verifier=SceneVerifier(), max_attempts=1)
    world.agent = agent
    first = agent.process_instruction("Dépose le cube rouge sur le plateau bleu.")
    assert first.status == "clarification_needed"
    assert robot.calls == []
    agent.answer("le grand")
    assert agent.executed_plan.actions[0].object_id == "cube_red_2"


def test_answer_without_question_is_refused():
    agent, _ = s9_agent()
    with pytest.raises(AgentError):
        agent.answer("par couleur")


# --- lanceur --------------------------------------------------------------------


def test_run_seed_answers_the_s9_question():
    world = World(S9_CUBES)
    asked, agent = run_seed(FakeRobot(), "S9", 1, observer=world, replies=[])
    assert asked.status == "clarification_needed"
    assert not agent.motion_calls()

    # Réponse par défaut : le monde figé ne bouge pas, la mission échoue, mais elle a bien agi.
    result, agent = run_seed(FakeRobot(), "S9", 1, observer=World(S9_CUBES))
    assert result.status == "failure"
    assert agent.motion_calls()


class ResetRobot:
    def __init__(self, ok=True, down=2):
        self.ok, self.down = ok, down

    def reset(self):
        return self.ok

    def is_connected(self):
        self.down -= 1
        if self.down == 1:
            raise SandboxError("redémarrage")
        return self.down <= 0


def test_reset_waits_for_the_sandbox():
    reset_sandbox(ResetRobot(), pause=0)
    with pytest.raises(SandboxError, match="refusée"):
        reset_sandbox(ResetRobot(ok=False), pause=0)
    with pytest.raises(SandboxError, match="absente"):
        reset_sandbox(ResetRobot(down=10**9), timeout=0.01, pause=0)


def test_level3_script_passes_rules_and_answers(monkeypatch, capsys, tmp_path):
    calls = []

    def fake_run(api, scenario, seed, *, phrase, replies):
        calls.append((scenario, seed, phrase, replies))
        raise SandboxError("panne")

    monkeypatch.setattr(essais, "verifier_demo", lambda *_: None)
    monkeypatch.setattr(essais, "DOSSIER", tmp_path)
    monkeypatch.setattr(run_level3, "reset_sandbox", lambda api: calls.append("reset"))
    monkeypatch.setattr(run_level3, "run_seed", fake_run)
    code = run_level3.main(["S8", "--seed", "1", "--seed", "2", "--consigne", "règles", "--reponse", "oui"])
    assert code == 1
    assert calls == ["reset", ("S8", 1, "règles", ["oui"]), "reset", ("S8", 2, "règles", ["oui"])]
    assert "seed interrompue : panne" in capsys.readouterr().out


def test_level3_script_yields_to_the_demo_page(monkeypatch, capsys, tmp_path):
    # 18 décembre : une mission lancée depuis la page pendant S5, ordres mêlés.
    sent = []
    states = iter([{"running": False}, {"running": False}, {"running": True}])

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"mission": next(states)}

    monkeypatch.setattr(essais, "DOSSIER", tmp_path)
    monkeypatch.setattr(essais.requests, "get", lambda *_a, **_k: Reply())

    class Accepted:
        text = ""

    def post(self, method, path, **_):
        sent.append(path)
        return Accepted()

    monkeypatch.setattr(essais.SandboxClient, "_request", post)

    def two_orders(api, scenario, seed, **_):
        api._request("POST", "/move/joints/manipulator")
        api._request("POST", "/move/joints/manipulator")

    monkeypatch.setattr(run_level3, "run_seed", two_orders)
    assert run_level3.main(["S5", "--seed", "1", "--seed", "2", "--sans-reset"]) == 1
    assert sent == ["/move/joints/manipulator"]
    assert "Démo occupée" in capsys.readouterr().out


def test_the_demo_page_may_be_off(monkeypatch):
    def refused(*_a, **_k):
        raise essais.requests.ConnectionError

    monkeypatch.setattr(essais.requests, "get", refused)
    assert essais.verifier_demo(False) is None
    with pytest.raises(essais.requests.ConnectionError):
        essais.verifier_demo()


# --- panne après un dépôt réussi ----------------------------------------------


class CrashAfterRelease(FakeRobot):
    """La sandbox répond 500 au premier repli qui suit un dépôt (18 décembre, S9 seed 6115)."""

    def __init__(self, deposited=True, size="small"):
        super().__init__()
        self.size = size
        self.closed = self.released = self.crashed = False
        self.deposited = deposited

    def move_gripper(self, gripper):
        if self.closed and gripper > settings.GRIPPER_GRASP:
            self.released = True
        self.closed = gripper <= settings.GRIPPER_GRASP
        return super().move_gripper(gripper)

    def move_pose(self, **target):
        if self.released and not self.crashed:
            self.crashed = True
            raise SandboxError("GET /state/robot -> HTTP 500", status_code=500)
        return super().move_pose(**target)

    def observe(self):
        moved = self.released and (self.deposited or self.grasps > 1)
        return scene([
            cube("cube_yellow_1", "yellow", x=0.3, y=0.0),
            cube("cube_blue_1", "blue", self.size, on="red") if moved
            else cube("cube_blue_1", "blue", self.size, x=0.3, y=0.05),
            cube("cube_blue_2", "blue", x=0.3, y=-0.12),
        ])

    @property
    def grasps(self):
        return sum(call == ("gripper", settings.GRIPPER_GRASP) for call in self.calls)


@pytest.mark.parametrize("phrase", [
    "Mets le cube bleu le plus près du cube jaune sur le plateau rouge.",
    "Mets le grand cube bleu sur le plateau rouge.",  # sans relation : objet déjà posé repris
])
@pytest.mark.parametrize("deposited, grasps", [(True, 1), (False, 2)])
def test_a_crash_never_sends_the_arm_to_another_cube(deposited, grasps, phrase):
    robot = CrashAfterRelease(deposited, size="large" if "grand" in phrase else "small")
    agent = Agent(api=robot, observer=robot, verifier=SceneVerifier())
    result = agent.process_instruction(phrase)
    assert robot.crashed
    assert result.success, result.explanation
    assert robot.grasps == grasps  # déjà posé : aucune autre prise ; sinon, le même cube
    assert "(cube_blue_1), saisi en" in result.explanation
