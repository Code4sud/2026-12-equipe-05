"""Pince : la sandbox exécute /move/gripper puis répond parfois 500."""

import pytest

import robot.robot_api as robot_api
from robot.robot_api import MotionFailedError, SandboxClient, SandboxError


@pytest.fixture(autouse=True)
def fast_start_timeout(monkeypatch):
    monkeypatch.setattr(robot_api, "GRIPPER_START_TIMEOUT", 0.05)


class FakeSandbox(SandboxClient):
    """Sandbox simulée.

    Après la commande, chaque lecture de l'état fait avancer la pince d'un
    pas dans ``trajectory`` (par défaut : directement à la cible).
    """

    def __init__(self, start=17.0, trajectory=None, http_status=200):
        super().__init__(base_url="http://fake", poll_interval=0, idle_timeout=2)
        self.angle = start
        self.trajectory = list(trajectory) if trajectory is not None else None
        self.http_status = http_status
        self.commanded = None

    def _request(self, method, path, **kwargs):
        assert (method, path) == ("POST", "/move/gripper")
        self.commanded = kwargs["json"]["gripper"]
        if self.trajectory is None:
            self.trajectory = [self.commanded]
        if self.http_status >= 400:
            raise SandboxError(f"HTTP {self.http_status}", status_code=self.http_status)

        class Response:
            def json(self):
                return {"success": True}

        return Response()

    def get_state(self):
        if self.commanded is not None and self.trajectory:
            self.angle = self.trajectory.pop(0)
        return {
            "status": {"connected": True},
            "joints": {"data": {"gripper": self.angle}},
            "move": {
                "data": {
                    "state": "idle",
                    "planning": False,
                    "executing": False,
                    "moving": False,
                    "manipulator_executing": False,
                    "gripper_executing": False,
                    "has_result": False,
                    "success": True,
                    "error_message": "",
                }
            },
        }


def test_gripper_reaches_target():
    api = FakeSandbox()
    assert api.move_gripper(60.0)["gripper"] == 60.0


def test_http_500_is_ignored_when_the_gripper_moved():
    api = FakeSandbox(http_status=500)
    result = api.move_gripper(60.0)
    assert result["gripper"] == 60.0
    assert result["http_status"] == 500


def test_other_http_errors_still_raise():
    api = FakeSandbox(http_status=422)
    with pytest.raises(SandboxError):
        api.move_gripper(60.0)


def test_slow_gripper_that_starts_late_is_followed_to_the_target():
    # Constaté : l'angle ne bouge pas tout de suite, puis ~10 degrés par seconde.
    api = FakeSandbox(start=10.0, trajectory=[10.0, 10.0, 10.0, 15.0, 30.0, 45.0, 56.5, 59.9])
    assert api.move_gripper(60.0)["gripper"] == 59.9


def test_closing_blocked_by_an_object_is_a_grasp():
    api = FakeSandbox(start=60.0, trajectory=[50.0, 40.0, 31.0, 31.0, 31.0, 31.0, 31.0], http_status=500)
    result = api.move_gripper(20.0)
    assert result["blocked"] is True
    assert result["gripper"] == 31.0


def test_gripper_that_did_not_move_raises():
    api = FakeSandbox(start=17.0, trajectory=[17.0] * 200, http_status=500)
    with pytest.raises(MotionFailedError, match="17.0 degrés au lieu de 60.0"):
        api.move_gripper(60.0)


def test_opening_that_stops_halfway_raises():
    api = FakeSandbox(start=17.0, trajectory=[30.0, 40.0] + [40.0] * 10)
    with pytest.raises(MotionFailedError, match="40.0 degrés"):
        api.move_gripper(60.0)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"seed": 42}, True),  # réponse actuelle de la sandbox, sans champ success
        ({"success": True}, True),
        ({"success": False}, False),
        ({"sucess": False}, False),  # ancienne faute côté serveur
    ],
)
def test_load_scenario_reads_the_sandbox_reply(body, expected):
    class Sandbox(SandboxClient):
        def _request(self, method, path, **kwargs):
            class Response:
                def json(self):
                    return body

            return Response()

    assert Sandbox().load_scenario("S1", 42) is expected
