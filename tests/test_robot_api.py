"""Pince : la sandbox exécute /move/gripper puis répond parfois 500."""

import pytest

import robot.robot_api as robot_api
from robot.robot_api import MotionFailedError, SandboxClient, SandboxError


@pytest.fixture
def mode_idle(monkeypatch):
    """Ancienne attente complète (SANDBOX_WAIT=idle)."""
    monkeypatch.setattr(robot_api, "WAIT_MODE", "idle")


@pytest.fixture(autouse=True)
def fast_start_timeout(monkeypatch):
    monkeypatch.setattr(robot_api, "GRIPPER_START_TIMEOUT", 0.05)
    monkeypatch.setattr(robot_api, "GRIPPER_DEPART_TIMEOUT", 0.05)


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


def test_slow_gripper_that_starts_late_is_followed_to_the_target(mode_idle):
    # Constaté : l'angle ne bouge pas tout de suite, puis ~10 degrés par seconde.
    api = FakeSandbox(start=10.0, trajectory=[10.0, 10.0, 10.0, 15.0, 30.0, 45.0, 56.5, 59.9])
    assert api.move_gripper(60.0)["gripper"] == 59.9


def test_closing_blocked_by_an_object_is_a_grasp():
    api = FakeSandbox(start=60.0, trajectory=[50.0, 40.0, 31.0, 31.0, 31.0, 31.0, 31.0], http_status=500)
    result = api.move_gripper(20.0)
    assert result["blocked"] is True
    assert result["gripper"] == 31.0


def test_closing_that_starts_after_the_short_delay_is_still_a_grasp(monkeypatch):
    # S1 seed 1, simulation ralentie : rien pendant plus de 3 s, puis la pince
    # se ferme sur le cube. Ce n'est pas une commande restée sans effet.
    import time

    monkeypatch.setattr(robot_api, "GRIPPER_DEPART_TIMEOUT", 5.0)

    class Lente(FakeSandbox):
        def get_state(self):
            time.sleep(0.02)
            return super().get_state()

    api = Lente(start=30.0, trajectory=[30.0] * 10 + [20.0, 17.5] + [17.5] * 8, http_status=500)
    result = api.move_gripper(0.0)
    assert result["blocked"] is True
    assert result["gripper"] == 17.5


@pytest.mark.parametrize("drift", [26.0, 25.0])
def test_a_drift_before_closing_is_not_a_stop(monkeypatch, drift):
    # S5 seed 1, 18 décembre : 25,5 puis 26,0 immobile, jugé raté en 2,5 s,
    # alors que la pince se fermait ensuite sur le cube (17,5).
    monkeypatch.setattr(robot_api, "GRIPPER_DEPART_TIMEOUT", 5.0)
    api = FakeSandbox(start=25.5, trajectory=[drift] * 8 + [21.0, 17.5] + [17.5] * 8, http_status=500)
    result = api.move_gripper(0.0)
    assert result["blocked"] is True
    assert result["gripper"] == 17.5


def test_a_jaw_straightening_a_cube_is_given_time(monkeypatch):
    # S5 seed 1, 18 décembre : butée à 25,7 pendant 6 s et plus, puis prise à 17,5.
    monkeypatch.setattr(robot_api, "GRIPPER_DEPART_TIMEOUT", 0.0)

    class Working(FakeSandbox):
        def get_state(self):
            state = super().get_state()
            state["move"]["data"]["gripper_executing"] = bool(self.trajectory)
            return state

    api = Working(start=30.0, trajectory=[27.0] + [25.7] * 20 + [21.0] + [17.5] * 8)
    monkeypatch.setattr(api, "ensure_ready", lambda: None)
    assert api.move_gripper(0.0) == {"success": True, "gripper": 17.5, "blocked": True}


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

        def wait_until_settled(self, timeout=None, calm=1.0):
            return {}

    assert Sandbox().load_scenario("S1", 42) is expected


def _move_data(moving, success=True):
    return {
        "state": "succeeded" if success else "aborted", "planning": False, "executing": False,
        "moving": moving, "manipulator_executing": False, "gripper_executing": False,
        "has_result": True, "success": success, "error_message": None,
    }


class SettlingSandbox(SandboxClient):
    """Après le chargement, la sandbox annonce « moving » quelques lectures."""

    def __init__(self, busy_reads, success=True):
        super().__init__(poll_interval=0.001)
        self.busy_reads = busy_reads
        self.success = success
        self.reads = 0
        self.calls = []

    def _request(self, method, path, **kwargs):
        self.calls.append((method, path))

        class Response:
            def json(self):
                return {"seed": 42}

        return Response()

    def get_state(self):
        self.reads += 1
        return {"move": {"data": _move_data(self.reads <= self.busy_reads, self.success)}}


def test_load_scenario_waits_until_the_arm_settles():
    api = SettlingSandbox(busy_reads=5)
    assert api.load_scenario("S1", 42) is True
    assert api.reads > 5  # les lectures « moving » sont passées avant le retour


def test_settling_ignores_a_failed_or_stopped_previous_move():
    api = SettlingSandbox(busy_reads=0, success=False)
    assert api.wait_until_settled(calm=0.01)["move"]["data"]["success"] is False


def test_settling_times_out_if_the_arm_never_stops():
    api = SettlingSandbox(busy_reads=10**9)
    with pytest.raises(TimeoutError):
        api.wait_until_settled(timeout=0.05)


def test_opening_nearly_complete_is_accepted(mode_idle):
    # Constaté en démo : ouverture vers 60 jugée figée à 58 en fin de course lente.
    api = FakeSandbox(start=17.0, trajectory=[40.0, 55.0] + [57.96] * 10)
    assert api.move_gripper(60.0)["gripper"] == pytest.approx(57.96)


def test_closing_short_of_target_without_object_still_raises():
    # La tolérance large ne vaut que pour l'ouverture.
    api = FakeSandbox(start=60.0, trajectory=[60.0] * 20)
    with pytest.raises(MotionFailedError):
        api.move_gripper(20.0)


class BusySandbox(SandboxClient):
    """Bras « executing » pendant ``busy_reads`` lectures de l'état."""

    def __init__(self, busy_reads):
        super().__init__(base_url="http://fake", poll_interval=0.001)
        self.busy_reads = busy_reads
        self.reads = 0

    def get_state(self):
        self.reads += 1
        busy = self.reads <= self.busy_reads
        return {"status": {"connected": True}, "move": {"data": {
            **_move_data(busy), "state": "executing" if busy else "succeeded",
        }}}


def test_ensure_ready_waits_for_the_arm_to_free_up(mode_idle):
    api = BusySandbox(busy_reads=5)
    api.ensure_ready(timeout=2)
    assert api.reads > 5


def test_ensure_ready_refuses_an_arm_that_stays_busy(mode_idle):
    api = BusySandbox(busy_reads=10**9)
    with pytest.raises(robot_api.NotReadyError, match="robot occupé"):
        api.ensure_ready(timeout=0.05)


# --- attente à la tolérance près (SANDBOX_WAIT=tolerance, par défaut) ---------


def test_tolerance_ensure_ready_does_not_wait_for_the_convergence_tail():
    # Mesuré : la sandbox accepte un ordre pendant la fin de convergence.
    api = BusySandbox(busy_reads=10**9)
    api.ensure_ready(timeout=0.05)
    assert api.reads == 1


def test_tolerance_opening_returns_as_soon_as_wide_enough():
    api = FakeSandbox(start=17.0, trajectory=[30.0, 45.0, 55.0, 57.0, 58.0, 59.0, 59.5, 60.0])
    angle = api.move_gripper(60.0)["gripper"]
    assert 60.0 - robot_api.GRIPPER_OPEN_TOLERANCE <= angle < 60.0
    assert api.trajectory  # la fin de course n'a pas été attendue


class SettlingJoints(SandboxClient):
    """POST réussi avec final_joints_deg ; l'état publié converge lentement."""

    def __init__(self, readings):
        super().__init__(base_url="http://fake", poll_interval=0)
        self.readings = list(readings)
        self.reads = 0

    def _request(self, method, path, **kwargs):
        class Response:
            def json(self):
                return {"success": True, "final_joints_deg": {"shoulder_pan": 94.0}}

        return Response()

    def get_state(self):
        self.reads += 1
        pan = self.readings.pop(0) if self.readings else 93.99
        return {"status": {"connected": True}, "joints": {"data": {"shoulder_pan": pan}},
                "move": {"data": {**_move_data(True), "state": "succeeded"}}}


def test_tolerance_joint_move_returns_once_within_settle_degrees():
    api = SettlingJoints([90.0, 91.5, 92.6, 93.0, 93.5, 93.8, 93.9])
    api.move_joints(shoulder_pan=94.0)
    # ensure_ready lit 90.0 ; 91.5 est encore loin ; 92.6 est à 1,5° près.
    assert api.reads == 3


def test_a_big_object_that_stops_the_jaw_early_is_a_grasp(monkeypatch):
    # S9 seed 918, 18 décembre : grosse balle, pince de 30 à 25,3, jugée en panne.
    monkeypatch.setattr(robot_api, "GRIPPER_DEPART_TIMEOUT", 0.0)
    api = FakeSandbox(start=30.0, trajectory=[25.3] * 20)
    assert api.move_gripper(0.0)["blocked"] is True
