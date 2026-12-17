"""Rangements S3 et S4 (issue #12) : un cube à la fois, sur des scènes simulées."""

from agent.agent import Agent
from agent.models import Scene
from agent.nlp_parser import parse_instruction
from agent.perception import StaticSceneObserver
from agent.planner import build_plan, clearance, next_action, pending_moves
from agent.scenarios import PHRASES, run_seed
from agent.verifier import MissionVerifier, verify_sort
from tests.test_scenarios import FakeRobot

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
    agent = Agent(api=robot, observer=world, verifier=MissionVerifier(), max_attempts=max_attempts)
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
    assert sum(1 for call in robot.calls if call == ("gripper", 20.0)) == 3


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


def test_verify_sort_names_every_misplaced_cube():
    instruction = parse_instruction(PHRASES["S3"])
    partly = scene([cube("cube_red_1", "red", on="red"), S3_START[1], S3_START[2]])
    verdict = verify_sort(instruction, partly)
    assert verdict.status == "failure"
    assert "cube_blue_1 n'est pas sur platform_blue_1" in verdict.last_error
    assert "cube_yellow_1 n'est pas sur platform_yellow_1" in verdict.last_error
    done = scene([cube(c["id"], c["color"], on=c["color"]) for c in S3_START])
    assert pending_moves(instruction, done) == []
    ok = verify_sort(instruction, done)
    assert ok.success
    assert "cube_red_1 sur platform_red_1" in ok.explanation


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
