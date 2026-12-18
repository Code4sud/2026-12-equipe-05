"""Cinématique et parcours articulaires, sans réseau ni mouvement réel."""

import math
from contextlib import contextmanager

import numpy as np
import pytest

from agent.agent import Agent
from agent.models import DestinationSelector, Instruction, ObjectSelector, Scene
from agent.perception import AlwaysSuccessVerifier, StaticSceneObserver
from agent.planner import ReachError, build_plan, to_controller_steps
from config import settings
from robot.kinematics import KinematicsError, forward, inverse
from robot.robot_api import MotionFailedError
from robot.robot_controller import execute_pick, execute_place
from verification import Check, GraspChecker


@pytest.fixture
def mode_joints(monkeypatch):
    monkeypatch.setattr(settings, "GRASP_MODE", "joints")


@pytest.mark.parametrize("target,yaw,offset", [
    ((0.27, -0.06, 0.035), 30, 0.009),
    ((0.27, 0.06, 0.12), -35, -0.006),
    ((0.30, 0.0, 0.045), None, 0),
])
def test_inverse_directe_limites_et_orientation(target, yaw, offset):
    joints = inverse(*target, yaw_deg=yaw, jaw_offset=offset)
    position, rotation = forward(joints, jaw_offset=offset)
    assert np.linalg.norm(position - target) < 0.001
    assert rotation[2, 2] <= -math.cos(math.radians(settings.GRASP_MAX_TILT_DEG)) + 1e-10
    for name, angle in joints.items():
        low, high = settings.JOINT_LIMITS[name]
        assert low <= angle <= high
    if yaw is not None:
        jaw_yaw = math.degrees(math.atan2(rotation[1, 0], rotation[0, 0]))
        assert math.remainder(jaw_yaw - yaw, 90) == pytest.approx(0, abs=1e-5)


def test_directe_retrouve_une_pose_mesuree_par_le_service():
    joints = dict(zip(settings.JOINT_NAMES, (20, -30, 40, 25, 30)))
    position, _ = forward(joints, frame="sandbox")
    # POST /kinematics/forward sur la sandbox, sans mouvement.
    measured = [0.2855384662771691, -0.08281227738633835, 0.11502907687071248]
    assert np.linalg.norm(position - measured) < 0.0001


def test_refuse_cible_inatteignable_et_inclinaison_impossible():
    with pytest.raises(KinematicsError, match="inatteignable"):
        inverse(0.7, 0, 0.035)
    with pytest.raises(KinematicsError, match="inatteignable"):
        inverse(0.27, 0, 0.12, max_tilt_deg=0)


class Robot:
    def __init__(self):
        self.events = []
        self.xyz = None

    def move_pose(self, **pose):
        self.events.append(("pose", pose))

    def move_joints(self, **joints):
        if len(joints) == len(settings.JOINT_NAMES):
            self.xyz = forward(joints)[0]
            self.events.append(("joints", self.xyz))
        else:
            self.events.append(("joints_partiel", joints))

    def move_gripper(self, gripper):
        self.events.append(("pince", gripper))
        return {"gripper": gripper}

    def stop(self):
        self.events.append(("stop", None))


@pytest.mark.parametrize("execute,height", [
    (execute_pick, settings.GRASP_Z_SMALL), (execute_place, settings.PLACE_Z),
])
def test_descente_et_remontee_verticales(mode_joints, execute, height):
    robot = Robot()
    followed = []

    @contextmanager
    def observer(step):
        followed.append(step["action"])
        yield

    trace = execute(robot, 0.27, -0.06, observer=observer)
    points = np.array([position for event, position in robot.events if event == "joints"])
    assert followed == [entry["action"] for entry in trace]
    assert followed[:2] == ["approach", "open" if execute is execute_pick else "lower"]
    assert np.max(np.linalg.norm(points[:, :2] - [0.27, -0.06], axis=1)) < 0.001
    assert np.max(np.abs(np.diff(points[:, 2]))) <= settings.GRASP_STEP_M + 1e-9
    assert np.min(points[:, 2]) == pytest.approx(height)
    assert points[0, 2] == pytest.approx(settings.APPROACH_Z)
    assert points[-1] == pytest.approx(points[0])
    assert points == pytest.approx(points[::-1])


def test_defaut_articulaire_et_plan_prevalide(mode_joints):
    scene = Scene.model_validate({
        "objects": [{"id": "cube", "type": "cube", "color": "blue", "yaw_deg": 30,
                     "position": {"x": .27, "y": -.06}}],
        "platforms": [{"id": "plateau", "color": "blue", "position": {"x": .28, "y": .07}}],
    })
    goal = Instruction(action="move_object", object=ObjectSelector(color="blue"),
                       destination=DestinationSelector(color="blue"))
    plan = build_plan(goal, scene)
    pick, place = to_controller_steps(plan, scene)
    assert (pick["x"], pick["y"], pick["yaw_deg"]) == (0.27, -0.06, 30)
    assert (place["x"], place["y"]) == (0.28, 0.07)

    # La saisie seule est atteignable à cette hauteur, mais son approche
    # sort de la portée de la pince inclinée au maximum autorisé.
    scene.objects[0].position.x = 0.415
    inverse(0.415, -0.06, settings.GRASP_Z_SMALL)
    robot = Robot()
    agent = Agent(api=robot, observer=StaticSceneObserver(scene), verifier=AlwaysSuccessVerifier())
    result = agent.process_instruction("Dépose le cube bleu sur le plateau bleu")
    assert result.status == "failure"
    assert not robot.events
    with pytest.raises(ReachError, match="cube hors de portée"):
        build_plan(goal, scene)


def test_agent_controle_avant_la_levee_et_reessaie_sur_place(mode_joints):
    scene = Scene.model_validate({
        "objects": [{"id": "cube", "type": "cube", "color": "blue",
                     "position": {"x": .27, "y": -.06}}],
    })
    robot = Robot()
    checks = []

    def grasp_check(action, before):
        checks.append(len(robot.events))
        assert robot.events[-1] == ("pince", settings.GRIPPER_GRASP)
        assert robot.xyz == pytest.approx((0.27, -0.06, settings.GRASP_Z_SMALL))
        return Check(len(checks) == 2, "contrôle simulé")

    agent = Agent(api=robot, observer=StaticSceneObserver(scene), verifier=AlwaysSuccessVerifier(),
                  grasp_check=grasp_check)
    agent.instruction = Instruction(action="pick_object", object=ObjectSelector(color="blue"))
    result = agent.call_tool("move_robot")
    assert [check["ok"] for check in result["grasp_checks"]] == [False, True]
    reopen, up, down, close = robot.events[checks[0]:checks[1]]
    assert reopen == ("pince", settings.GRIPPER_OPEN)
    assert up[1][2] > down[1][2]
    assert up[1][2] - down[1][2] <= settings.GRASP_STEP_M + 1e-9
    assert close == ("pince", settings.GRIPPER_GRASP)
    journal = [line for line in agent.journal if line.name == "robot_step" and "start" in line.arguments]
    assert [line.arguments["step"] for line in journal][-3:] == ["close", "verify_result", "lift"]
    assert any(line.error for line in journal if line.arguments["step"] == "verify_result")


def test_verificateur_avant_levee_detecte_une_fermeture_a_vide(mode_joints):
    scene = Scene.model_validate({
        "objects": [{"id": "cube", "type": "cube", "color": "blue",
                     "position": {"x": .27, "y": -.06}}],
    })
    goal = Instruction(action="pick_object", object=ObjectSelector(color="blue"))
    robot = Robot()
    checker = GraspChecker(robot, StaticSceneObserver(scene))
    action = build_plan(goal, scene).actions[0]
    check = checker.before_lift(action, scene, {"gripper": settings.GRIPPER_GRASP})
    assert not check.ok
    assert not robot.events


def test_arret_sur_echec_d_un_pas_articulaire(mode_joints):
    class RobotEnPanne(Robot):
        def move_joints(self, **joints):
            super().move_joints(**joints)
            if len(self.events) == 3:
                raise MotionFailedError("aborted", "échec simulé")

    robot = RobotEnPanne()
    with pytest.raises(MotionFailedError):
        execute_pick(robot, .27, -.06)
    assert [event for event, _ in robot.events] == ["joints", "pince", "joints", "stop"]


@pytest.mark.parametrize("roll", [-30, 0, 60])
def test_milieu_des_doigts_dans_le_repere_du_service(roll):
    joints = dict(zip(settings.JOINT_NAMES, (20, -30, 40, 25, roll)))
    doigt, axes = forward(joints, frame="sandbox")
    milieu, rotation = forward(joints, jaw_offset=-.022)
    assert milieu == pytest.approx(doigt - .022 * axes[:, 0], abs=1e-8)
    assert rotation == pytest.approx(axes)
    if roll == 0:
        assert abs(axes[2, 0]) < .001  # fermeture transversale, même poignet incliné


def test_petit_cube_entre_les_doigts_au_dessus_de_la_table(mode_joints):
    from robot.kinematics import vertical_path

    # Vue de dessus S1 : dessus à 984 mm, table à 1009 mm.
    trajet = vertical_path(.2481, .0772, settings.APPROACH_Z, settings.GRASP_Z_SMALL)
    bout, _ = forward(trajet[-1])
    assert -.020 < bout[2] < .005
    assert len(trajet) >= 3


@pytest.mark.parametrize("x,y", [(.2526, .1917), (.2481, .0772), (.3685, -.0347)])
def test_centre_des_doigts_au_niveau_de_la_face_superieure(mode_joints, x, y):
    from robot.kinematics import vertical_path

    scene = Scene.model_validate({"objects": [{
        "id": "cube", "type": "cube", "color": "blue", "size": "small",
        "position": {"x": x, "y": y, "z": .005},
    }]})
    goal = Instruction(action="pick_object", object=ObjectSelector(color="blue"))
    plan = build_plan(goal, scene)
    pick, = to_controller_steps(plan, scene)
    path = vertical_path(pick["x"], pick["y"], settings.APPROACH_Z, pick["z"])
    tip, rotation = forward(path[-1])
    contact = tip + rotation[:, 2] * ((.005 - tip[2]) / rotation[2, 2])
    assert np.linalg.norm(contact[:2] - [x, y]) < .001
    assert scene.objects[0].position.x == x
    assert scene.objects[0].position.y == y


def test_large_cube_close_to_the_base_is_reached_with_a_varying_tilt():
    # S2 seed 1, 17 décembre : grand cube à 19 cm de la base. Aucune inclinaison
    # unique ne passe ; la descente redresse la pince en gardant l'aplomb.
    import math

    from config import settings
    from robot.kinematics import _drift, forward, jaw_offset_for, vertical_path

    offset = jaw_offset_for("large")
    path = vertical_path(0.1734, -0.0811, settings.APPROACH_Z, settings.GRASP_Z_LARGE,
                         yaw_deg=-0.2, jaw_offset=offset)
    tip, rotation = forward(path[-1], jaw_offset=offset)
    assert math.hypot(tip[0] - 0.1734, tip[1] + 0.0811) < 0.002
    assert math.degrees(math.acos(-rotation[2, 2])) < 5
    assert max(_drift(a, b, 0.1734, -0.0811, offset) for a, b in zip(path, path[1:])) <= 0.004


def test_large_cubes_open_wider_than_small_ones():
    from config import settings
    from robot.kinematics import jaw_offset_for

    assert settings.GRIPPER_OPEN_LARGE > settings.GRIPPER_OPEN
    assert abs(jaw_offset_for("large")) > abs(jaw_offset_for("small"))
