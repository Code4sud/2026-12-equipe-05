"""Rangements S3 et S4 (issue #12) : un cube à la fois, sur des scènes simulées."""

import math
from pathlib import Path

import pytest

from agent.agent import Agent
from agent.models import Instruction, ObjectSelector, Scene
from agent.nlp_parser import parse_instruction
from agent.perception import StaticSceneObserver
from agent.planner import build_plan, clearance, next_action, to_controller_steps
from agent.scenarios import PHRASES, run_seed
from agent.suivi_tri import SuiviTri
from config import settings
from verification import SceneVerifier, verify_mission
from robot.kinematics import forward, vertical_path
from robot.robot_api import MotionFailedError
from tests.test_scenarios import FakeRobot
from vision.calibration import load_calibration
from vision.vision import decode_depth, decode_rgb, observe

TRAYS = {"red": (0.30, 0.15), "blue": (0.30, 0.0), "yellow": (0.30, -0.15)}


def tray(color):
    x, y = TRAYS[color]
    return {"id": f"platform_{color}_1", "color": color, "position": {"x": x, "y": y}}


def cube(id, color, size="small", x=0.22, y=0.0, on=None):
    """Cube sur la table, ou posé au centre du plateau ``on``."""
    if on is not None:
        x, y = TRAYS[on]
    return {
        "id": id,
        "type": "cube",
        "color": color,
        "size": size,
        "position": {"x": x, "y": y, "z": 0.005},
        "on_tray": f"platform_{on}_1" if on else None,
    }


def scene(cubes, trays=("red", "blue", "yellow")):
    return Scene.model_validate({"objects": cubes, "platforms": [tray(c) for c in trays]})


class World:
    """Scène qui suit les déplacements de l'agent.

    Chaque objet déplacé arrive sur son plateau, sauf ``miss[id]`` fois
    (dépôt raté : l'objet reste où il était).
    """

    def __init__(self, cubes, trays=("red", "blue", "yellow"), miss=None):
        self.cubes = {c["id"]: c for c in cubes}
        self.trays = trays
        self.miss = dict(miss or {})
        self.agent = None
        self._seen = 0

    def observe(self):
        if self.agent is not None:
            for move in self.agent.moves[self._seen:]:
                if self.miss.get(move["object"], 0) > 0:
                    self.miss[move["object"]] -= 1
                    continue
                c = self.cubes[move["object"]]
                color = move["destination"].split("_")[1]
                self.cubes[c["id"]] = cube(c["id"], c["color"], c["size"], on=color)
            self._seen = len(self.agent.moves)
        return scene(list(self.cubes.values()), self.trays)


def run(phrase, world, max_attempts=3):
    robot = FakeRobot()
    agent = Agent(api=robot, observer=world, verifier=SceneVerifier(), max_attempts=max_attempts)
    world.agent = agent
    return agent.process_instruction(phrase), agent, robot


S3_START = [
    cube("cube_red_1", "red", y=0.12),
    cube("cube_blue_1", "blue", y=-0.02),
    cube("cube_yellow_1", "yellow", y=-0.16),
]


# --- S3 : par couleur --------------------------------------------------------


def test_s3_moves_each_cube_once_then_verifies_everything():
    result, agent, robot = run(PHRASES["S3"], World(S3_START))
    assert result.success, result.explanation
    assert sorted((m["object"], m["destination"], m["status"]) for m in agent.moves) == [
        ("cube_blue_1", "platform_blue_1", "ok"),
        ("cube_red_1", "platform_red_1", "ok"),
        ("cube_yellow_1", "platform_yellow_1", "ok"),
    ]
    assert result.attempts == 3
    # Compte-rendu : chaque déplacement est listé.
    assert "Déplacements : 1. " in result.explanation
    for obj in ("cube_red_1", "cube_blue_1", "cube_yellow_1"):
        assert obj in result.explanation
    # Une nouvelle observation après chaque déplacement : un cube à la fois.
    names = [entry["name"] for entry in agent.journal_dicts()]
    assert names.count("move_robot") == 3
    for i, name in enumerate(names):
        if name == "move_robot":
            assert names[i + 1] == "observe_scene"
    # Trois saisies réellement commandées au bras.
    assert sum(1 for call in robot.calls if call == ("gripper", settings.GRIPPER_GRASP)) == 3


def test_cube_already_on_its_tray_is_not_moved_again():
    start = [S3_START[0], cube("cube_blue_1", "blue", on="blue"), S3_START[2]]
    result, agent, _ = run(PHRASES["S3"], World(start))
    assert result.success
    assert "cube_blue_1" not in [m["object"] for m in agent.moves]
    assert len(agent.moves) == 2


def test_already_sorted_scene_moves_nothing():
    done = [cube(c["id"], c["color"], on=c["color"]) for c in S3_START]
    result, agent, robot = run(PHRASES["S3"], World(done))
    assert result.success
    assert agent.moves == []
    assert not [c for c in robot.calls if c[0] == "pose"]
    assert "Aucun déplacement : la scène était déjà rangée" in result.explanation


# --- S4 : par taille -----------------------------------------------------------


def test_s4_sorts_by_size_not_by_cube_color():
    start = [
        cube("cube_blue_1", "blue", "large", y=0.10),
        cube("cube_red_1", "red", "small", y=-0.10),
        cube("cube_red_2", "red", "large", x=0.18, y=-0.22),
    ]
    result, agent, _ = run(PHRASES["S4"], World(start, trays=("red", "blue")))
    assert result.success, result.explanation
    destinations = {m["object"]: m["destination"] for m in agent.moves}
    # Grands sur le rouge, petits sur le bleu, quelle que soit leur couleur.
    assert destinations == {
        "cube_blue_1": "platform_red_1",
        "cube_red_2": "platform_red_1",
        "cube_red_1": "platform_blue_1",
    }


# --- Ordre des prises -------------------------------------------------------


def test_most_isolated_cube_is_taken_first():
    s = scene([
        cube("cube_red_1", "red", y=0.02),
        cube("cube_red_2", "red", y=0.05),  # collé au premier
        cube("cube_yellow_1", "yellow", x=0.18, y=-0.25),  # isolé
    ])
    first = next_action(build_plan(parse_instruction(PHRASES["S3"]), s), s)
    assert first.object_id == "cube_yellow_1"
    assert clearance(s.objects[2], s) > clearance(s.objects[0], s)


# --- Échec partiel ----------------------------------------------------------


def test_missed_deposit_is_retried_for_that_cube_only():
    result, agent, _ = run(PHRASES["S3"], World(S3_START, miss={"cube_blue_1": 1}))
    assert result.success, result.explanation
    tries = [m["object"] for m in agent.moves]
    assert len(tries) == 4
    assert tries.count("cube_blue_1") == 2
    assert tries.count("cube_red_1") == tries.count("cube_yellow_1") == 1
    failed = [m for m in agent.moves if m["status"] != "ok"]
    assert [m["object"] for m in failed] == ["cube_blue_1"]
    assert "non vu sur le plateau" in failed[0]["status"]


def test_cube_that_never_lands_is_abandoned_without_blocking_the_others():
    result, agent, _ = run(PHRASES["S3"], World(S3_START, miss={"cube_blue_1": 99}), max_attempts=2)
    assert result.status == "failure"
    tries = [m["object"] for m in agent.moves]
    assert tries.count("cube_blue_1") == 2
    ok = {m["object"] for m in agent.moves if m["status"] == "ok"}
    assert ok == {"cube_red_1", "cube_yellow_1"}
    assert "cube_blue_1" in result.last_error
    assert "Abandonné" in result.last_error
    assert "Déplacements" in result.explanation


# --- Vérification -------------------------------------------------------------


def test_final_verdict_names_a_cube_left_behind():
    instruction = parse_instruction(PHRASES["S3"])
    partly = scene([cube("cube_red_1", "red", on="red"), S3_START[1], S3_START[2]])
    verdict, _ = verify_mission(instruction, partly)
    assert verdict.status == "failure"
    assert "cube_blue_1" in verdict.last_error


def test_run_seed_accepts_s3_and_s4():
    robot = FakeRobot()
    done = scene([cube(c["id"], c["color"], on=c["color"]) for c in S3_START])
    result, _ = run_seed(robot, "S3", 4, observer=StaticSceneObserver(done))
    assert result.success
    assert robot.calls[0] == ("scenario", "S3", 4)


def test_unreachable_cube_is_reported_and_the_others_are_sorted():
    # Constaté sur l'image S4 : un cube à 8 cm de la base, hors de portée
    # une fois le point piloté reculé de TIP_OFFSET_M.
    start = [
        cube("cube_red_1", "red", "large", y=0.10),
        cube("cube_red_3", "red", "small", x=0.083, y=-0.05),
    ]
    result, agent, _ = run(PHRASES["S4"], World(start, trays=("red", "blue")))
    assert result.status == "failure"
    assert [m["object"] for m in agent.moves] == ["cube_red_1"]
    assert agent.moves[0]["status"] == "ok"
    assert "Non planifiable" in result.last_error
    assert "cube_red_3" in result.last_error


# --- Exceptions et identifiants renumérotés ---------------------------------


class RenumberedWorld(World):
    """Comme la vraie vision : les ids sont redonnés de gauche à droite à chaque photo."""

    def __init__(self, cubes, **kwargs):
        super().__init__(cubes, **kwargs)
        self.offsets = {}

    def observe(self):
        seen = super().observe()
        objects = []
        for color in ("red", "blue", "yellow"):
            same = sorted((o for o in seen.objects if o.color == color), key=lambda o: -o.position.y)
            objects += [o.model_copy(update={"id": f"cube_{color}_{i}"}) for i, o in enumerate(same, 1)]
        return seen.model_copy(update={"objects": objects})


S7 = "Range les petits cubes par couleur, sauf le bleu le plus à droite qui va sur le plateau jaune."


def test_exception_keeps_naming_the_same_cube_after_it_moved():
    # Le bleu le plus à droite part sur le jaune : l'autre bleu devient à son
    # tour « le plus à droite » parmi ceux de la table, mais garde le bleu.
    start = [
        cube("cube_blue_1", "blue", y=0.10),
        cube("cube_blue_2", "blue", x=0.20, y=-0.24),
        cube("cube_red_1", "red", x=0.18, y=0.20),
    ]
    result, agent, _ = run(S7, RenumberedWorld(start))
    assert result.success, result.explanation
    assert {m["object"]: m["destination"] for m in agent.moves} == {
        "cube_blue_1": "platform_blue_1",
        "cube_blue_2": "platform_yellow_1",
        "cube_red_1": "platform_red_1",
    }
    assert len(agent.moves) == 3


def test_failed_robot_never_reports_a_sorted_scene():
    class Panne(FakeRobot):
        def move_joints(self, wait=True, **targets):
            raise MotionFailedError("failed", "in_collision")

        move_pose = move_joints

    world = World(S3_START, miss={c["id"]: 99 for c in S3_START})
    agent = Agent(api=Panne(), observer=world, verifier=SceneVerifier(), max_attempts=1)
    world.agent = agent
    result = agent.process_instruction(PHRASES["S3"])
    assert result.status == "failure"
    assert len(agent.moves) == 3
    assert all("in_collision" in m["status"] for m in agent.moves)


def test_tracking_finds_a_cube_hidden_in_the_first_photo():
    hidden = cube("cube_blue_2", "blue", x=0.24, y=0.22)
    instruction = parse_instruction(PHRASES["S3"])
    suivi = SuiviTri(instruction, scene(S3_START))
    suivi.mettre_a_jour(scene([*S3_START, hidden]))
    assert sorted(c.vu.id for c in suivi.en_attente()) == [
        "cube_blue_1", "cube_blue_2", "cube_red_1", "cube_yellow_1",
    ]


# --- Grands cubes -------------------------------------------------------------

SCENES = Path(__file__).parent / "fixtures" / "scenes"


@pytest.mark.parametrize("name", ["S2", "S4", "S7", "S9"])
def test_large_cubes_fit_between_the_open_fingers(name):
    """Sur les vraies images : hauteur dans le cube et largeur sous l'ouverture de 44 mm."""
    seen, _, _ = observe(
        decode_rgb((SCENES / f"{name}_rgb.png").read_bytes()),
        decode_depth((SCENES / f"{name}_depth.png").read_bytes()),
        load_calibration(),
    )
    large = [o for o in seen.objects if o.type == "cube" and o.size == "large" and not o.partial]
    assert large
    for obj in large:
        assert obj.yaw_deg is not None and abs(obj.yaw_deg) < 3  # cubes alignés sur la table
        plan = build_plan(Instruction(action="pick_object", object=ObjectSelector(color=obj.color, size="large")),
                          seen.model_copy(update={"objects": [obj]}))
        [pick] = to_controller_steps(plan, seen)
        tip, axes = forward(
            vertical_path(pick["x"], pick["y"], settings.APPROACH_Z, pick["z"], yaw_deg=pick["yaw_deg"],
                          jaw_offset=settings.OPEN_JAW_OFFSET_LARGE_M)[-1],
            jaw_offset=settings.OPEN_JAW_OFFSET_LARGE_M,
        )
        assert -0.020 < tip[2] < 0.005  # au-dessus de la table, 1 cm au moins sous le dessus
        skew = abs(math.remainder(math.degrees(math.atan2(axes[1, 0], axes[0, 0])) - obj.yaw_deg, 90))
        width = 0.035 * (math.cos(math.radians(skew)) + math.sin(math.radians(skew)))
        assert width < 2 * abs(settings.OPEN_JAW_OFFSET_LARGE_M) - 0.02  # 1 cm de marge par doigt
    assert all(o.yaw_deg is None for o in seen.objects if o.size == "small")  # réglage conservé


def test_large_cubes_are_dropped_without_overlapping():
    start = [cube(f"cube_red_{i}", "red", "large", y=y) for i, y in enumerate((0.14, 0.0, -0.14), 1)]
    plan = build_plan(parse_instruction(PHRASES["S4"]), scene(start, trays=("red", "blue")))
    drops = [w.position for a in plan.actions for w in a.waypoints if w.label == "dépôt"]
    gaps = [max(abs(a.x - b.x), abs(a.y - b.y)) for i, a in enumerate(drops) for b in drops[i + 1:]]
    assert min(gaps) >= 0.035
