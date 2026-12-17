"""Script de calibration, avec une fausse sandbox : aucune requête réseau."""

import json

import cv2
import numpy as np
import pytest

import robot.robot_api as robot_api
from scripts import calibrate


def png(image):
    return cv2.imencode(".png", image)[1].tobytes()


class FakeApi:
    table_mm = 1009
    depth_error = None
    return_error = None

    def is_connected(self):
        return True

    def is_idle(self):
        return True

    def get_image(self, view):
        if view == "top_depth":
            if self.depth_error:
                raise self.depth_error
            return png(np.full((720, 1280), self.table_mm, np.uint16))
        return png(np.zeros((8, 8, 3), np.uint8))

    def get_state(self):
        return {"pose": {"data": {"x": 0.22, "y": 0.0, "z": 0.06}}}

    def move_pose(self, x, y, z):
        if self.return_error and z == 0.22:
            raise self.return_error


@pytest.fixture
def api(monkeypatch):
    fake = FakeApi()
    monkeypatch.setattr(robot_api, "SandboxClient", lambda: fake)
    monkeypatch.setattr(calibrate, "GRID", [(0.22, 0.0, 0.06)])
    monkeypatch.setattr(calibrate.time, "sleep", lambda _: None)
    return fake


def test_capture_writes_the_points(api, tmp_path):
    assert calibrate.capture(tmp_path / "run") == 0
    data = json.loads((tmp_path / "run" / "points.json").read_text(encoding="utf-8"))
    assert data["table_depth_m"] == pytest.approx(1.009)
    assert len(data["points"]) == 1


def test_capture_never_overwrites_noted_pixels(api, tmp_path):
    points = tmp_path / "points.json"
    points.write_text("pixels notés à la main", encoding="utf-8")
    assert calibrate.capture(tmp_path) == 1
    assert points.read_text(encoding="utf-8") == "pixels notés à la main"


def test_capture_survives_a_depth_error(api, tmp_path):
    api.depth_error = robot_api.SandboxError("500")
    assert calibrate.capture(tmp_path) == 1


def test_capture_refuses_an_empty_depth(api, tmp_path):
    api.table_mm = 0
    assert calibrate.capture(tmp_path) == 1


def test_timeout_on_the_way_back_keeps_the_points(api, tmp_path):
    api.return_error = TimeoutError("robot toujours occupé")
    assert calibrate.capture(tmp_path) == 0
    assert (tmp_path / "points.json").exists()


def test_fit_refuses_identical_points_and_writes_nothing(tmp_path, monkeypatch):
    config = tmp_path / "calibration.json"
    monkeypatch.setattr(calibrate, "DEFAULT_PATH", config)
    points = tmp_path / "points.json"
    row = {"image": "p0.png", "pose": [0.22, 0.0, 0.06], "tip_pixel": [636, 298]}
    points.write_text(json.dumps({"table_depth_m": 1.009, "table_z_m": -0.02, "points": [row] * 3}))
    assert calibrate.fit(points, write=True) == 1
    assert not config.exists()
