"""Gestes évités par le contrôleur : pince déjà ouverte, bras déjà replié."""

import pytest

from config import settings
from config.settings import GRIPPER_OPEN, OPEN_JAW_OFFSET_LARGE_M, SAFE_POSE
from robot.kinematics import forward
from robot.robot_api import MotionFailedError
from robot.robot_controller import _open_if_needed, clear_view, execute_pick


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


# --- descente refusée par MoveIt --------------------------------------------


class BrasRefusant(Bras):
    """Refuse toute descente au plus bas avec ces angles de poignet."""

    def __init__(self, refuse, statut="planning_failed"):
        super().__init__()
        self.refuse, self.statut, self.joints, self.refus = refuse, statut, {}, 0

    def get_state(self):
        return {**super().get_state(), "joints": {"data": self.joints}}

    def stop(self):
        pass

    def move_joints(self, **joints):
        bas = forward(joints, jaw_offset=OPEN_JAW_OFFSET_LARGE_M)[0][2] < 0
        if bas and self.refuse(joints["wrist_roll"]):
            self.refus += 1
            raise MotionFailedError(self.statut, "FAILURE")
        super().move_joints(**joints)
        self.joints = joints


def _saisir(bras, monkeypatch):
    monkeypatch.setattr(settings, "GRASP_MODE", "joints")
    # Positions de S9 seed 6115, grand cube bleu près de la balle jaune.
    return execute_pick(bras, 0.3539, -0.0534, z=-0.005, size="large", yaw_deg=-0.2)


def test_descente_refusee_reessayee_pince_tournee(monkeypatch):
    bras = BrasRefusant(lambda roulis: roulis > 60)
    trace = _saisir(bras, monkeypatch)
    assert bras.refus == 1
    assert [e["action"] for e in trace] == [
        "approach", "open", "approach", "lower", "close", "lift"]
    # Remontée avec l'ancienne orientation avant de tourner, puis prise avec la nouvelle.
    hauteurs = [(round(forward(j, jaw_offset=OPEN_JAW_OFFSET_LARGE_M)[0][2], 2), j["wrist_roll"] > 60)
                for nom, j in bras.appels if nom == "move_joints"]
    assert hauteurs == [(0.08, True), (0.04, True), (0.08, True),
                        (0.08, False), (0.04, False), (-0.01, False), (0.04, False), (0.08, False)]


def test_deux_orientations_refusees_echec_signale(monkeypatch):
    bras = BrasRefusant(lambda roulis: True)
    with pytest.raises(MotionFailedError):
        _saisir(bras, monkeypatch)
    assert bras.refus == 2


def test_une_panne_d_execution_ne_fait_pas_tourner_la_pince(monkeypatch):
    bras = BrasRefusant(lambda roulis: True, statut="execution_failed")
    with pytest.raises(MotionFailedError):
        _saisir(bras, monkeypatch)
    assert bras.refus == 1
