from agent.models import Scene
from agent.perception import StaticSceneObserver
from agent.scenarios import format_journal, run_seed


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


def tray(id, color, x=0.3, y=0.0):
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
            cube("c_blue", "blue", x=0.30, y=0.15, on_tray="t_blue"),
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
        cube("y_large", "yellow", "large", x=0.30, y=-0.15, on_tray="t_yellow"),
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
    before = scene(cube("c_blue", "blue", y=0.1), tray("t_blue", "blue", y=0.15))
    after = scene(cube("c_blue", "blue", y=0.1), tray("t_blue", "blue", y=0.15))
    result, _agent = run_seed(
        FakeRobot(),
        "S1",
        1,
        observer=StaticSceneObserver(after, repeat=[before, after]),
    )
    assert result.status == "failure"
    assert "n'est pas sur" in result.explanation
