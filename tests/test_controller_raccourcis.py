"""Gestes évités par le contrôleur : pince déjà ouverte, bras déjà replié."""

from config.settings import GRIPPER_OPEN, SAFE_POSE
from robot.robot_controller import _open_if_needed, clear_view


class Bras:
    def __init__(self, gripper=0.0, pose=(0.0, 0.0, 0.0)):
        self.gripper = gripper
        self.pose = pose
        self.appels = []

    def gripper_angle(self):
        return self.gripper

    def get_state(self):
        x, y, z = self.pose
        return {"pose": {"data": {"x": x, "y": y, "z": z}}}

    def move_gripper(self, gripper):
        self.appels.append(("move_gripper", gripper))
        return {"gripper": gripper}

    def move_pose(self, x, y, z):
        self.appels.append(("move_pose", x, y, z))

    def move_joints(self, **joints):
        self.appels.append(("move_joints", joints))


def test_pince_deja_ouverte_n_est_pas_rouverte():
    bras = Bras(gripper=GRIPPER_OPEN - 1)
    assert _open_if_needed(bras)["skipped"]
    assert bras.appels == []


def test_pince_fermee_est_ouverte():
    bras = Bras(gripper=0.0)
    _open_if_needed(bras)
    assert bras.appels == [("move_gripper", GRIPPER_OPEN)]


def test_sans_lecture_d_angle_la_pince_est_ouverte():
    class Minimal:
        def __init__(self):
            self.appels = []

        def move_gripper(self, gripper):
            self.appels.append(gripper)

    bras = Minimal()
    _open_if_needed(bras)
    assert bras.appels == [GRIPPER_OPEN]


def test_vue_degagee_sans_second_repli_si_deja_replie():
    bras = Bras(pose=tuple(float(v) for v in SAFE_POSE))
    clear_view(bras)
    assert [a[0] for a in bras.appels] == ["move_joints"]


def test_vue_degagee_avec_repli_si_bras_ailleurs():
    bras = Bras(pose=(0.3, -0.1, 0.08))
    clear_view(bras)
    assert [a[0] for a in bras.appels] == ["move_pose", "move_joints"]
