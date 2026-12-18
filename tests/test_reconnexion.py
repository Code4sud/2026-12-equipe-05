"""Coupures de la sandbox pendant une mission (18 décembre) : reprendre, sauf si elle a redémarré."""

import time

import pytest
import requests

import robot.robot_api as robot_api
from robot.robot_api import SandboxClient, SandboxError, SandboxRestartedError


class Reply:
    status_code = 200
    text = ""

    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body


class CutSession:
    """Coupe les ``cuts`` premières requêtes qui suivent l'ordre, puis répond."""

    def __init__(self, cuts=3, clock_after=20.0, error=requests.ConnectionError):
        self.cuts, self.clock_after, self.error = cuts, clock_after, error
        self.clock, self.orders = 10.0, 0

    def request(self, method, url, timeout=None, **kwargs):
        if method == "POST":
            self.orders += 1
        if self.orders and self.cuts:
            self.cuts -= 1
            self.clock = self.clock_after
            raise self.error("coupure")
        if method == "POST":
            return Reply({"success": True, "final_joints_deg": {"shoulder_pan": 10.0}})
        return Reply({"so101f": {
            "status": {"connected": True},
            "joints": {"timestamp": self.clock, "data": {"shoulder_pan": 10.0}},
            "move": {"data": {"manipulator_executing": False}},
        }})


def client(session, timeout=5.0):
    api = SandboxClient(base_url="http://fake", poll_interval=0)
    api.session, api.reconnect_timeout = session, timeout
    return api


@pytest.fixture(autouse=True)
def tolerance(monkeypatch):
    monkeypatch.setattr(robot_api, "WAIT_MODE", "tolerance")


def test_a_cut_order_is_sent_again_once_the_sandbox_is_back():
    session = CutSession()
    client(session).move_joints(shoulder_pan=10.0)
    assert session.orders == 2


def test_a_restarted_simulation_stops_the_mission():
    session = CutSession(clock_after=1.0)
    with pytest.raises(SandboxRestartedError, match="redémarré"):
        client(session).move_joints(shoulder_pan=10.0)
    assert session.orders == 1


@pytest.mark.parametrize("session, timeout", [
    (CutSession(cuts=10**9), 0.05),             # ne revient jamais
    (CutSession(), 0.0),                        # reprise non demandée
    (CutSession(error=requests.ReadTimeout), 5.0),  # l'ordre court peut-être encore
])
def test_the_order_is_not_sent_again(session, timeout):
    with pytest.raises(SandboxError, match="injoignable"):
        client(session, timeout).move_joints(shoulder_pan=10.0)
    assert session.orders == 1


def test_an_emergency_stop_ends_the_wait():
    session = CutSession(cuts=10**9)
    api = client(session)

    def stop():
        raise RuntimeError("arrêt d'urgence")

    api._before_retry = stop
    with pytest.raises(RuntimeError, match="urgence"):
        api.move_joints(shoulder_pan=10.0)
    assert session.orders == 1


def test_a_lasting_failure_is_waited_for_only_once():
    api = client(CutSession(cuts=10**9), timeout=0.05)
    with pytest.raises(SandboxError):
        api.move_joints(shoulder_pan=10.0)
    began = time.monotonic()
    for _ in range(5):
        with pytest.raises(SandboxError):
            api.get_state()
    assert time.monotonic() - began < 0.05


def test_the_next_page_mission_waits_again():
    from agent.ui_server import _ClientMission

    api = _ClientMission(lambda: None)
    api.reconnect_timeout, api._sim_time = 0.0, 99.0
    api.rearmer()
    assert api.reconnect_timeout > 0 and api._sim_time is None
