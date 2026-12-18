import json
import math
from pathlib import Path

import pytest

from agent.models import (
    DestinationSelector,
    Instruction,
    ObjectSelector,
    PICK_AND_PLACE_STEPS,
    Plan,
    PlanAction,
    Point,
    Scene,
    SpatialRelation,
    Waypoint,
)
from agent.planner import (
    PlanningError,
    ReachError,
    _driven_point,
    build_plan,
    replan,
    select_object,
    select_platform,
    to_controller_steps,
    validate_plan,
)
from config import settings
from config.settings import (
    GRASP_Z_LARGE,
    GRASP_Z_SMALL,
    MAX_ATTEMPTS,
    PLACE_Z,
    SAFE_POSE,
    TIP_OFFSET_M,
    TOP_DOWN_MAX_RADIUS_M,
    TRAY_HALF_SIZE,
)
from robot.robot_controller import execute_plan
from vision.calibration import load_calibration, pixel_to_robot_at_height

pytestmark = pytest.mark.usefixtures("mode_pose")

POINTS = Path(__file__).parent / "fixtures" / "calibration" / "points.json"


def cube(id, color, size="small", x=0.2, y=0.0):
    return {
        "id": id,
        "type": "cube",
        "color": color,
        "size": size,
        "position": {"x": x, "y": y, "z": 0.0},
    }


def driven(x, y):
    """Point piloté attendu pour un bout de mâchoires en (x, y)."""
    reach = math.hypot(x, y)
    return x - TIP_OFFSET_M * x / reach, y - TIP_OFFSET_M * y / reach


def tray(id, color, x=0.25, y=0.0):
    return {"id": id, "color": color, "position": {"x": x, "y": y}}


S1 = Scene.model_validate(
    {
        "objects": [
            cube("c_red", "red", y=0.10),
            cube("c_blue", "blue", y=0.0),
            cube("c_yellow", "yellow", y=-0.10),
        ],
        "platforms": [tray("t_blue", "blue", x=0.25, y=0.15)],
    }
)

S2 = Scene.model_validate(
    {
        "objects": [
            cube("y_large", "yellow", "large", x=0.20, y=0.05),
            cube("y_small", "yellow", "small", x=0.20, y=-0.05),
            cube("b_large", "blue", "large", x=0.20, y=0.12),
        ],
        "platforms": [
            tray("t_red", "red", x=0.24, y=0.15),
            tray("t_blue", "blue", x=0.28, y=0.0),
            tray("t_yellow", "yellow", x=0.24, y=-0.15),
        ],
    }
)


def instruction(**fields):
    return Instruction.model_validate(fields)


# --- sélection -------------------------------------------------------------------


def test_color_and_size_pick_the_large_yellow():
    [obj] = select_object(ObjectSelector(color="yellow", size="large"), S2)
    assert obj.id == "y_large"


def test_rightmost_tray_is_the_smallest_y():
    assert select_platform(DestinationSelector(relative_position="right"), S2).id == "t_yellow"
    assert select_platform(DestinationSelector(relative_position="left"), S2).id == "t_red"


def test_same_color_tray_follows_the_object():
    [obj] = select_object(ObjectSelector(color="blue", size="large"), S2)
    assert select_platform(DestinationSelector(same_color_as_object=True), S2, obj).id == "t_blue"


def test_two_matches_for_one_object_is_ambiguous():
    with pytest.raises(PlanningError, match="ambigu"):
        select_object(ObjectSelector(color="yellow"), S2)


def test_missing_object_is_refused():
    with pytest.raises(PlanningError, match="aucun objet"):
        select_object(ObjectSelector(color="red", size="large"), S1)


def test_s5_closest_blue_to_the_yellow():
    scene = Scene.model_validate(
        {
            "objects": [
                cube("b_far", "blue", x=0.10, y=0.20),
                cube("b_near", "blue", x=0.22, y=-0.02),
                cube("b_mid", "blue", x=0.30, y=0.10),
                cube("yellow", "yellow", x=0.20, y=0.0),
                cube("red", "red", x=0.21, y=0.01),
            ]
        }
    )
    selector = ObjectSelector(
        color="blue",
        spatial=SpatialRelation(relation="closest_to", reference=ObjectSelector(color="yellow")),
    )
    [obj] = select_object(selector, scene)
    assert obj.id == "b_near"


def test_s6_third_blue_left_of_last_yellow_ignores_detection_order():
    scene = Scene.model_validate(
        {
            "objects": [
                cube("b4", "blue", y=0.15),
                cube("y_last", "yellow", y=-0.10),
                cube("b1", "blue", y=-0.05),
                cube("y_first", "yellow", y=0.20),
                cube("b3", "blue", y=0.10),
                cube("b2", "blue", y=0.0),
            ]
        }
    )
    selector = ObjectSelector(
        color="blue",
        spatial=SpatialRelation(
            relation="left_of",
            rank=3,
            reference=ObjectSelector(color="yellow", spatial=SpatialRelation(relation="last")),
        ),
    )
    [obj] = select_object(selector, scene)
    assert obj.id == "b3"


def test_rank_beyond_available_objects_is_refused():
    scene = Scene.model_validate(
        {"objects": [cube("b1", "blue", y=0.05), cube("y", "yellow", y=0.0)]}
    )
    selector = ObjectSelector(
        color="blue",
        spatial=SpatialRelation(relation="left_of", rank=2, reference=ObjectSelector(color="yellow")),
    )
    with pytest.raises(PlanningError, match="rang 2"):
        select_object(selector, scene)


def test_spatial_without_calibration_is_refused():
    scene = Scene.model_validate(
        {"objects": [{"id": "b", "type": "cube", "color": "blue"}]}
    )
    selector = ObjectSelector(color="blue", spatial=SpatialRelation(relation="rightmost"))
    with pytest.raises(PlanningError, match="calibration"):
        select_object(selector, scene)


# --- plans ----------------------------------------------------------------------


def test_s1_plan_has_the_full_pick_and_place():
    plan = build_plan(
        instruction(
            action="move_object",
            object={"color": "blue"},
            destination={"color": "blue"},
        ),
        S1,
    )
    [action] = plan.actions
    assert action.object_id == "c_blue"
    assert action.destination_id == "t_blue"
    assert tuple(action.steps) == PICK_AND_PLACE_STEPS
    grasp = next(w for w in action.waypoints if w.label == "saisie")
    drop = next(w for w in action.waypoints if w.label == "dépôt")
    assert (grasp.position.x, grasp.position.y, grasp.position.z) == (0.2, 0.0, GRASP_Z_SMALL)
    assert (drop.position.x, drop.position.y, drop.position.z) == (0.25, 0.15, PLACE_Z)


def test_s2_large_cube_uses_the_large_grasp_height():
    plan = build_plan(
        instruction(
            action="move_object",
            object={"color": "yellow", "size": "large"},
            destination={"relative_position": "right"},
        ),
        S2,
    )
    [action] = plan.actions
    assert (action.object_id, action.destination_id) == ("y_large", "t_yellow")
    grasp = next(w for w in action.waypoints if w.label == "saisie")
    assert grasp.position.z == GRASP_Z_LARGE


def test_s3_sort_skips_a_cube_already_on_its_tray():
    scene = Scene.model_validate(
        {
            "objects": [
                cube("r1", "red", x=0.18, y=0.10),
                cube("b_done", "blue", x=0.28, y=0.0),
                cube("b2", "blue", x=0.20, y=-0.10),
            ],
            "platforms": [
                tray("t_red", "red", x=0.24, y=0.15),
                tray("t_blue", "blue", x=0.28, y=0.0),
            ],
        }
    )
    plan = build_plan(
        instruction(
            action="sort_objects",
            rules=[{"object": {"quantity": "all"}, "destination": {"same_color_as_object": True}}],
        ),
        scene,
    )
    assert [(a.object_id, a.destination_id) for a in plan.actions] == [
        ("r1", "t_red"),
        ("b2", "t_blue"),
    ]


def test_s4_sorts_by_size_not_by_cube_color():
    scene = Scene.model_validate(
        {
            "objects": [
                cube("l_yellow", "yellow", "large", x=0.18, y=0.10),
                cube("s_red", "red", "small", x=0.20, y=0.0),
                cube("l_blue", "blue", "large", x=0.20, y=-0.10),
            ],
            "platforms": [
                tray("t_red", "red", x=0.25, y=0.10),
                tray("t_blue", "blue", x=0.25, y=-0.10),
            ],
        }
    )
    plan = build_plan(
        instruction(
            action="sort_objects",
            rules=[
                {"object": {"size": "large", "quantity": "all"}, "destination": {"color": "red"}},
                {"object": {"size": "small", "quantity": "all"}, "destination": {"color": "blue"}},
            ],
        ),
        scene,
    )
    assert {(a.object_id, a.destination_id) for a in plan.actions} == {
        ("l_yellow", "t_red"),
        ("l_blue", "t_red"),
        ("s_red", "t_blue"),
    }


def test_s7_exception_is_removed_from_the_general_rule():
    scene = Scene.model_validate(
        {
            "objects": [
                cube("b_left", "blue", x=0.20, y=0.10),
                cube("b_right", "blue", x=0.18, y=-0.12),
                cube("r_small", "red", x=0.20, y=0.0),
                cube("r_large", "red", "large", x=0.12, y=0.05),
            ],
            "platforms": [
                tray("t_red", "red", x=0.24, y=0.15),
                tray("t_blue", "blue", x=0.28, y=0.0),
                tray("t_yellow", "yellow", x=0.24, y=-0.15),
            ],
        }
    )
    plan = build_plan(
        instruction(
            action="sort_objects",
            rules=[
                {
                    "object": {"size": "small", "quantity": "all"},
                    "destination": {"same_color_as_object": True},
                }
            ],
            exceptions=[
                {
                    "object": {"color": "blue", "size": "small", "spatial": {"relation": "rightmost"}},
                    "destination": {"color": "yellow"},
                }
            ],
        ),
        scene,
    )
    moves = {a.object_id: a.destination_id for a in plan.actions}
    assert moves == {"b_right": "t_yellow", "b_left": "t_blue", "r_small": "t_red"}


def test_s5_pick_only_has_no_destination():
    scene = Scene.model_validate(
        {"objects": [cube("b", "blue", y=0.05), cube("y", "yellow", y=0.0)]}
    )
    plan = build_plan(
        instruction(
            action="pick_object",
            object={
                "color": "blue",
                "spatial": {"relation": "closest_to", "reference": {"color": "yellow"}},
            },
        ),
        scene,
    )
    [action] = plan.actions
    assert action.destination_id is None
    assert "move_to_destination" not in action.steps
    [step] = to_controller_steps(plan, scene)
    assert (step["type"], step["z"], step["size"]) == ("pick", GRASP_Z_SMALL, "small")
    assert (step["x"], step["y"]) == pytest.approx(driven(0.2, 0.05))


def test_clarification_blocks_the_plan():
    with pytest.raises(PlanningError, match="précision"):
        build_plan(
            instruction(action="move_object", clarification_needed="Lequel des deux ?"),
            S1,
        )


def test_missing_tray_produces_no_plan():
    with pytest.raises(PlanningError, match="aucun plateau red"):
        build_plan(
            instruction(
                action="move_object",
                object={"color": "red"},
                destination={"color": "red"},
            ),
            S1,
        )


def test_tidy_scene_needs_no_action():
    scene = Scene.model_validate(
        {
            "objects": [cube("b", "blue", x=0.28, y=0.0)],
            "platforms": [tray("t_blue", "blue", x=0.28, y=0.0)],
        }
    )
    with pytest.raises(PlanningError, match="déjà rangée"):
        build_plan(
            instruction(
                action="sort_objects",
                rules=[{"object": {"quantity": "all"}, "destination": {"same_color_as_object": True}}],
            ),
            scene,
        )


# --- validation, contrôleur et replanification -------------------------------------


def test_out_of_workspace_target_is_refused(monkeypatch):
    monkeypatch.setattr("agent.planner.TOP_DOWN_MAX_RADIUS_M", 0.65)
    scene = Scene.model_validate(
        {
            "objects": [cube("far", "blue", x=0.58, y=0.0)],
            "platforms": [tray("t_blue", "blue")],
        }
    )
    with pytest.raises(PlanningError, match="hors volume"):
        build_plan(
            instruction(action="move_object", object={"color": "blue"}, destination={"color": "blue"}),
            scene,
        )


def test_plan_on_unknown_object_is_refused():
    plan = Plan(
        actions=[
            PlanAction(
                object_id="ghost",
                steps=["approach_object"],
                waypoints=[Waypoint(label="saisie", position=Point(x=0.2, y=0.0, z=0.03))],
            )
        ]
    )
    with pytest.raises(PlanningError, match="ghost"):
        validate_plan(plan, S1)


def test_controller_steps_aim_with_the_jaw_tips():
    plan = build_plan(
        instruction(action="move_object", object={"color": "blue"}, destination={"color": "blue"}),
        S1,
    )
    pick, place = to_controller_steps(plan, S1)
    assert (pick["type"], pick["z"], pick["size"]) == ("pick", GRASP_Z_SMALL, "small")
    assert (place["type"], place["z"]) == ("place", PLACE_Z)
    assert (pick["x"], pick["y"]) == pytest.approx((0.2 - TIP_OFFSET_M, 0.0))
    assert (place["x"], place["y"]) == pytest.approx(driven(0.25, 0.15))
    # Le point piloté est en arrière du dépôt, à la distance calibrée.
    assert math.hypot(0.25 - place["x"], 0.15 - place["y"]) == pytest.approx(TIP_OFFSET_M)


def test_tip_offset_matches_the_recorded_poses():
    """Pixel du bout des mâchoires → point piloté : on retrouve la pose de /state/robot."""
    calibration = load_calibration()
    for p in json.loads(POINTS.read_text(encoding="utf-8"))["points"]:
        x, y, _ = pixel_to_robot_at_height(*p["tip_pixel"], p["pose"][2], calibration)
        assert math.dist(_driven_point(x, y), p["pose"][:2]) < 0.02


def test_target_too_close_to_the_base_is_refused_before_moving():
    scene = Scene.model_validate({"objects": [cube("b", "blue", x=0.10, y=0.0)]})
    with pytest.raises(PlanningError, match="trop proche"):
        build_plan(instruction(action="pick_object", object={"color": "blue"}), scene)


@pytest.mark.parametrize("hidden", ["object", "tray"])
def test_partly_hidden_target_is_refused(hidden):
    scene = S1.model_copy(deep=True)
    item = scene.objects[1] if hidden == "object" else scene.platforms[0]
    item.partial = True
    with pytest.raises(PlanningError, match="en partie caché"):
        build_plan(
            instruction(action="move_object", object={"color": "blue"}, destination={"color": "blue"}),
            scene,
        )


def test_on_tray_from_vision_wins_over_the_distance():
    # Cube au bord du plateau : la distance dirait non, la vision l'a vu dessus.
    scene = Scene.model_validate(
        {
            "objects": [{**cube("b", "blue", x=0.28, y=0.06), "on_tray": "t_blue"}],
            "platforms": [tray("t_blue", "blue", x=0.28, y=0.0)],
        }
    )
    sort = instruction(
        action="sort_objects",
        rules=[{"object": {"quantity": "all"}, "destination": {"same_color_as_object": True}}],
    )
    with pytest.raises(PlanningError, match="déjà rangée"):
        build_plan(sort, scene)
    scene.objects[0].on_tray = None
    assert build_plan(sort, scene).actions


class RecordingApi:
    """Enregistre les cibles envoyées, sans réseau."""

    def __init__(self):
        self.poses = []

    def move_pose(self, x, y, z):
        self.poses.append((x, y, z))

    def move_gripper(self, gripper):
        pass


def test_controller_moves_through_the_plan_waypoints():
    plan = build_plan(
        instruction(action="move_object", object={"color": "blue"}, destination={"color": "blue"}),
        S1,
    )
    api = RecordingApi()
    execute_plan(api, to_controller_steps(plan, S1))
    *tips, retreat = [(w.position.x, w.position.y, w.position.z) for w in plan.actions[0].waypoints]
    assert retreat == SAFE_POSE  # déjà un point piloté, envoyé tel quel
    expected = [(*driven(x, y), z) for x, y, z in tips] + [retreat]
    assert [c for pose in api.poses for c in pose] == pytest.approx([c for pose in expected for c in pose])


TWO_BLUES = Scene.model_validate(
    {
        "objects": [
            cube("b1", "blue", y=0.10),
            cube("b2", "blue", y=-0.10),
        ],
        "platforms": [tray("t_blue", "blue", x=0.27, y=0.0)],
    }
)


def _drops(plan):
    return [
        next((w.position.x, w.position.y) for w in action.waypoints if w.label == "dépôt")
        for action in plan.actions
    ]


def test_cubes_on_the_same_tray_get_distinct_drop_points():
    plan = build_plan(
        instruction(action="sort_objects", rules=[{"object": {"quantity": "all"}, "destination": {"same_color_as_object": True}}]),
        TWO_BLUES,
    )
    first, second = _drops(plan)
    assert first != second
    for x, y in (first, second):
        assert abs(x - 0.27) <= TRAY_HALF_SIZE and abs(y) <= TRAY_HALF_SIZE


def test_drop_avoids_a_cube_already_on_the_tray():
    scene = Scene.model_validate(
        {
            "objects": [cube("on_tray", "red", x=0.27, y=0.0), cube("b1", "blue", y=0.10)],
            "platforms": [tray("t_blue", "blue", x=0.27, y=0.0)],
        }
    )
    plan = build_plan(
        instruction(action="move_object", object={"color": "blue"}, destination={"color": "blue"}),
        scene,
    )
    [(x, y)] = _drops(plan)
    assert (x, y) != (0.27, 0.0)


def test_tray_side_without_calibration_is_refused():
    scene = Scene.model_validate(
        {
            "objects": [cube("b1", "blue")],
            "platforms": [tray("t_left", "red", y=0.15), {"id": "t_unknown", "color": "blue"}],
        }
    )
    with pytest.raises(PlanningError, match="calibration"):
        select_platform(DestinationSelector(relative_position="right"), scene)


def test_replan_stops_after_max_attempts():
    goal = instruction(action="move_object", object={"color": "blue"}, destination={"color": "blue"})
    assert replan(goal, S1, attempt=MAX_ATTEMPTS - 1).actions
    with pytest.raises(PlanningError, match="abandon"):
        replan(goal, S1, attempt=MAX_ATTEMPTS)

@pytest.mark.parametrize("planifier", [build_plan, lambda goal, scene: replan(goal, scene, attempt=1)])
def test_cube_distant_refuse_avant_compensation(planifier):
    scene = Scene.model_validate({"objects": [cube("far", "blue", x=0.375, y=0.193)]})
    goal = instruction(action="pick_object", object={"color": "blue"})

    with pytest.raises(ReachError, match=r"cube hors de portée .*42[.]2 cm, max 41 cm"):
        planifier(goal, scene)


def test_portee_configurable_et_borne_inclusive(monkeypatch):
    scene = Scene.model_validate({"objects": [cube("b", "blue", x=0.415)]})
    goal = instruction(action="pick_object", object={"color": "blue"})

    with pytest.raises(ReachError):
        build_plan(goal, scene)
    monkeypatch.setattr("agent.planner.TOP_DOWN_MAX_RADIUS_M", 0.415)
    assert build_plan(goal, scene).actions


def test_emplacement_de_depot_decale_hors_de_portee():
    scene = Scene.model_validate({
        "objects": [cube("b1", "blue"), cube("b2", "blue", y=0.10)],
        "platforms": [tray("t_blue", "blue", x=TOP_DOWN_MAX_RADIUS_M)],
    })
    goal = instruction(
        action="move_object",
        object={"color": "blue", "quantity": "all"},
        destination={"color": "blue"},
    )

    with pytest.raises(ReachError, match="dépôt hors de portée"):
        build_plan(goal, scene)


def test_drop_leaves_room_for_the_gripper_to_open():
    # S9 seed 1, positions lues le 18 décembre : grand cube rouge déjà sur le plateau rouge.
    from agent.models import Platform, Position
    from agent.planner import _drop_point

    tray = Platform(id="platform_red_1", color="red", position=Position(x=0.221, y=-0.158, z=0.0))
    x, y = _drop_point(tray, [(0.206, -0.155)], 0.04)
    assert math.dist((x, y), (0.206, -0.155)) >= 0.05
    assert (x, y) == pytest.approx((0.261, -0.158))


def test_a_small_shift_is_preferred_to_the_edge_of_the_tray():
    # S9 seed 918, 18 décembre : 4 cm de décalage, la grosse balle a fini sur le bord.
    from agent.models import Platform
    from agent.planner import _drop_point

    tray = Platform.model_validate(
        {"id": "platform_red_1", "color": "red", "position": {"x": 0.3623, "y": -0.0929}})
    x, y = _drop_point(tray, [(0.3307, -0.0667)], 0.04)
    assert math.dist((x, y), (0.3307, -0.0667)) >= 0.05  # la pince s'ouvre sans toucher le cube
    assert math.dist((x, y), (0.3623, -0.0929)) <= 0.0125


def test_a_large_ball_is_gripped_below_its_middle():
    # S9 seed 918, 18 décembre : doigts refermés sur l'équateur, balle chassée à 20 cm.
    from agent.planner import _pick_action

    ball = Scene.model_validate({"objects": [{
        "id": "ball_red_1", "type": "ball", "color": "red",
        "position": {"x": 0.1927, "y": -0.2005, "z": 0.016},
    }], "platforms": []}).objects[0]
    grasp = next(w.position for w in _pick_action(ball).waypoints if w.label == "saisie")
    middle = (0.016 + settings.TABLE_Z) / 2
    assert settings.TABLE_Z + 0.005 <= grasp.z <= middle - 0.005
    if settings.GRASP_MODE == "joints":  # pointe avancée : l'axe de la pince passe par le centre
        assert 0.001 < math.hypot(grasp.x, grasp.y) - math.hypot(0.1927, -0.2005) < 0.008
