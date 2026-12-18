from pathlib import Path

import pytest

from agent.agent import Agent
from agent.models import Instruction, Scene
from agent.perception import AlwaysSuccessVerifier, CameraSceneObserver, StaticSceneObserver
from agent.scenarios import PHRASES, format_journal, run_seed
from agent.verifier import verify_deposit
from config.settings import GRIPPER_OPEN, OBSERVE_PAN_DEG, WORKSPACE
from robot.robot_api import SandboxError
from scripts import run_level1

pytestmark = pytest.mark.usefixtures("mode_pose")

SCENES = Path(__file__).parent / "fixtures" / "scenes"


class FakeRobot:
    def __init__(self):
        self.calls = []

    def load_scenario(self, scenario_id, seed=None):
        self.calls.append(("scenario", scenario_id, seed))
        return True

    def move_pose(self, x, y, z, wait=True):
        self.calls.append(("pose", round(x, 3), round(y, 3), round(z, 3)))

    def move_gripper(self, gripper, wait=True):
        self.calls.append(("gripper", gripper))

    def move_joints(self, wait=True, **targets):
        self.calls.append(("joints", targets))

    def stop(self):
        self.calls.append("stop")


def cube(id, color, size="small", x=0.2, y=0.0, on_tray=None):
    return {
        "id": id,
        "type": "cube",
        "color": color,
        "size": size,
        "position": {"x": x, "y": y, "z": 0.0},
        "on_tray": on_tray,
    }


def tray(id, color, x=0.25, y=0.0):
    return {"id": id, "color": color, "position": {"x": x, "y": y}}


def scene(*items):
    objects = [item for item in items if "type" in item]
    platforms = [item for item in items if "type" not in item]
    return Scene.model_validate({"objects": objects, "platforms": platforms})


def test_s1_two_seeds_pick_where_the_cube_actually_is():
    grasp_y = []
    for seed, cube_y in ((1, 0.10), (2, -0.08)):
        before = scene(
            cube("c_blue", "blue", y=cube_y),
            cube("c_red", "red", y=0.0),
            tray("t_blue", "blue", y=0.15),
        )
        after = scene(
            cube("c_blue", "blue", x=0.25, y=0.15, on_tray="t_blue"),
            cube("c_red", "red", y=0.0),
            tray("t_blue", "blue", y=0.15),
        )
        robot = FakeRobot()
        result, agent = run_seed(
            robot,
            "S1",
            seed,
            observer=StaticSceneObserver(after, repeat=[before, after]),
        )
        assert result.success
        assert "t_blue" in result.explanation
        assert robot.calls[0] == ("scenario", "S1", seed)
        grasp = next(point for point in agent.plan.actions[0].waypoints if point.label == "saisie")
        assert grasp.position.y == cube_y
        grasp_y.append(grasp.position.y)
        assert any("observe_scene" in line and "objets" in line for line in format_journal(agent))
    assert grasp_y[0] != grasp_y[1]


def test_s2_places_the_large_yellow_on_the_right_tray():
    before = scene(
        cube("y_large", "yellow", "large", y=0.05),
        cube("y_small", "yellow", "small", y=-0.05),
        tray("t_red", "red", y=0.15),
        tray("t_blue", "blue", y=0.0),
        tray("t_yellow", "yellow", y=-0.15),
    )
    after = scene(
        cube("y_large", "yellow", "large", x=0.25, y=-0.15, on_tray="t_yellow"),
        cube("y_small", "yellow", "small", y=-0.05),
        tray("t_red", "red", y=0.15),
        tray("t_blue", "blue", y=0.0),
        tray("t_yellow", "yellow", y=-0.15),
    )
    robot = FakeRobot()
    result, agent = run_seed(
        robot, "S2", 1, observer=StaticSceneObserver(after, repeat=[before, after])
    )
    assert result.success
    assert agent.plan.actions[0].object_id == "y_large"
    assert agent.plan.actions[0].destination_id == "t_yellow"
    assert "y_small" not in result.explanation


def test_s1_fails_when_the_new_image_does_not_show_the_deposit():
    before = scene(cube("c_blue", "blue", y=0.08), tray("t_blue", "blue", y=0.15))
    after = scene(cube("c_blue", "blue", y=0.08), tray("t_blue", "blue", y=0.15))
    result, _agent = run_seed(
        FakeRobot(),
        "S1",
        1,
        observer=StaticSceneObserver(after, repeat=[before, after]),
    )
    assert result.status == "failure"
    assert "absent du plateau bleu" in result.explanation


class PhotoRobot(FakeRobot):
    """Faux bras dont la caméra rend les images enregistrées d'un scénario."""

    def __init__(self, name):
        super().__init__()
        self._name = name

    def get_image(self, view):
        self.calls.append("photo")
        return (SCENES / f"{self._name}_{'rgb' if view == 'top_rgb' else 'depth'}.png").read_bytes()


def test_recorded_photos_give_a_plan_inside_the_workspace():
    robot = PhotoRobot("S1")
    result, agent = run_seed(robot, "S1", 1, observer=CameraSceneObserver(robot))

    first_move = next(entry for entry in agent.journal if entry.name == "move_robot")
    assert first_move.error is None
    assert agent.plan.actions[0].object_id == "cube_blue_1"
    poses = [call[1:] for call in robot.calls if call[0] == "pose"]
    for pose in poses:
        for axis, value in zip("xyz", pose):
            assert WORKSPACE[axis][0] <= value <= WORKSPACE[axis][1]
    # Les images ne changent pas : le dépôt ne doit pas être confirmé.
    assert result.status == "failure"
    assert "absent du plateau" in result.last_error


def test_recorded_s2_refuses_the_distant_cube_without_motion():
    robot = PhotoRobot("S2")
    agent = Agent(api=robot, observer=CameraSceneObserver(robot), verifier=AlwaysSuccessVerifier())
    result = agent.process_instruction(PHRASES["S2"])

    first_move = next(entry for entry in agent.journal if entry.name == "move_robot")
    assert result.status == "failure"
    assert result.last_error == first_move.error
    assert "cube hors de portée (cube_yellow_2)" in first_move.error
    assert robot.calls == ["photo", "photo"]


def test_the_arm_leaves_the_view_first_and_the_gripper_opens_before_going_down():
    robot = PhotoRobot("S1")
    run_seed(robot, "S1", 1, observer=CameraSceneObserver(robot))
    photo = robot.calls.index("photo")
    assert robot.calls[photo - 1] == ("joints", {"shoulder_pan": OBSERVE_PAN_DEG})
    approach, opening, descent = robot.calls[photo + 2 : photo + 5]
    assert opening == ("gripper", GRIPPER_OPEN)
    assert approach[:3] == descent[:3] and descent[3] < approach[3]


def test_a_refused_scenario_stops_before_any_move():
    robot = FakeRobot()
    robot.load_scenario = lambda scenario_id, seed=None: False
    with pytest.raises(SandboxError, match="seed 2"):
        run_seed(robot, "S1", 2, observer=StaticSceneObserver(scene()))
    assert robot.calls == []


def test_level1_script_continues_after_an_interrupted_seed(monkeypatch, capsys):
    seen = []

    def interrupted(api, scenario, seed):
        seen.append(seed)
        raise SandboxError("sandbox injoignable")

    monkeypatch.setattr(run_level1, "run_seed", interrupted)
    monkeypatch.setattr("sys.argv", ["run_level1.py", "S1", "--seed", "1", "--seed", "2"])
    assert run_level1.main() == 1
    assert seen == [1, 2]
    assert capsys.readouterr().out.count("seed interrompue") == 2


DEPOSIT = Instruction.model_validate(
    {"action": "move_object", "object": {"color": "blue"}, "destination": {"color": "blue"}}
)


@pytest.mark.parametrize(
    "size, z, success",
    [("small", 0.005, True), ("large", 0.015, True), ("small", 0.06, False), ("small", 0.22, False)],
)
def test_a_cube_still_held_above_the_tray_is_not_a_deposit(size, z, success):
    held = cube("c_blue", "blue", size, x=0.30, on_tray="t_blue")
    held["position"]["z"] = z
    assert verify_deposit(DEPOSIT, scene(held, tray("t_blue", "blue"))).success is success


@pytest.mark.parametrize("hidden", ["cube", "tray"])
def test_a_partly_hidden_deposit_is_not_confirmed(hidden):
    seen = scene(cube("c_blue", "blue", x=0.30, on_tray="t_blue"), tray("t_blue", "blue"))
    (seen.objects if hidden == "cube" else seen.platforms)[0].partial = True
    result = verify_deposit(DEPOSIT, seen)
    assert result.status == "failure"
    assert "en partie caché" in result.last_error
