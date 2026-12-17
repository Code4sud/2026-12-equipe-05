"""Calibration pixel → base_link : fonctions pures, points enregistrés."""

import json
from pathlib import Path

import numpy as np
import pytest

from vision.calibration import (
    CalibrationPoint,
    Intrinsics,
    camera_to_robot,
    fit_calibration,
    load_calibration,
    looking_down_rotation,
    pixel_to_camera,
    pixel_to_robot,
    pixel_to_robot_at_height,
    robot_to_pixel,
)

POINTS = Path(__file__).parent / "fixtures" / "calibration" / "points.json"


@pytest.fixture
def calibration():
    return load_calibration()


def recorded():
    data = json.loads(POINTS.read_text(encoding="utf-8"))
    points = [CalibrationPoint(*p["tip_pixel"], *p["pose"]) for p in data["points"]]
    return data, points


def test_pixel_to_camera_pinhole():
    k = Intrinsics(fx=1000, fy=1000, cx=640, cy=360, width=1280, height=720)
    assert pixel_to_camera(640, 360, 1.0, k) == pytest.approx([0, 0, 1.0])
    assert pixel_to_camera(740, 310, 2.0, k) == pytest.approx([0.2, -0.1, 2.0])
    with pytest.raises(ValueError):
        pixel_to_camera(0, 0, 0.0, k)


def test_looking_down_rotation_is_proper():
    r = looking_down_rotation(-1.2)
    assert r @ r.T == pytest.approx(np.eye(3))
    assert np.linalg.det(r) == pytest.approx(1.0)
    # L'axe optique (Z caméra) pointe vers le bas du robot.
    assert (r @ [0, 0, 1])[2] == pytest.approx(-1.0)


def test_image_axes_match_robot_axes(calibration):
    # Vers le haut de l'image = loin de la base (+x) ; vers la gauche = +y.
    x0, y0, _ = pixel_to_robot_at_height(640, 400, 0.0, calibration)
    x_up, _, _ = pixel_to_robot_at_height(640, 300, 0.0, calibration)
    _, y_left, _ = pixel_to_robot_at_height(540, 400, 0.0, calibration)
    assert x_up > x0
    assert y_left > y0


def test_table_depth_gives_table_height(calibration):
    _, _, z = pixel_to_robot(300, 100, 1.009, calibration)
    assert z == pytest.approx(-0.02, abs=1e-6)


def test_round_trip(calibration):
    for point in [(0.2, 0.1, 0.0), (0.35, -0.2, 0.05), (0.1, 0.0, -0.02)]:
        u, v, depth = robot_to_pixel(*point, calibration)
        assert pixel_to_robot(u, v, depth, calibration) == pytest.approx(point, abs=1e-9)
        assert pixel_to_robot_at_height(u, v, point[2], calibration) == pytest.approx(point, abs=1e-9)


def test_base_link_projects_onto_the_robot_base(calibration):
    # Contrôle indépendant du fit : l'axe du moteur de base est vu vers (638, 635).
    # 15 px ≈ 1,5 cm à cette distance.
    u, v, _ = robot_to_pixel(0.0, 0.0, 0.0, calibration)
    assert abs(u - 638) < 15 and abs(v - 635) < 15


def test_recorded_points_are_not_collinear():
    _, points = recorded()
    xy = np.array([[p.x, p.y] for p in points])
    centered = xy - xy.mean(axis=0)
    # Deux directions couvertes : la plus petite valeur singulière n'est pas nulle.
    assert np.linalg.svd(centered, compute_uv=False)[-1] > 0.02


def test_recorded_points_within_two_centimeters(calibration):
    data, points = recorded()
    fit = fit_calibration(points, calibration.intrinsics, data["table_depth_m"] + data["table_z_m"])
    assert fit.max_error_m < 0.02
    assert fit.calibration.translation == pytest.approx(calibration.translation, abs=1e-3)


def test_fit_recovers_a_synthetic_camera():
    k = Intrinsics(fx=945, fy=945, cx=640, cy=360, width=1280, height=720)
    truth_r = looking_down_rotation(3.0)
    truth_t = np.array([0.25, 0.02, 0.989])
    offset = 0.08
    points = []
    for x, y, z in [(0.15, -0.1, 0.05), (0.25, 0.0, 0.1), (0.3, 0.12, 0.06), (0.2, 0.15, 0.08)]:
        radial = np.array([x, y]) / np.hypot(x, y)
        tip = np.array([x, y, z]) + offset * np.append(radial, 0.0)
        p_cam = truth_r.T @ (tip - truth_t)
        u = k.fx * p_cam[0] / p_cam[2] + k.cx
        v = k.fy * p_cam[1] / p_cam[2] + k.cy
        points.append(CalibrationPoint(u, v, x, y, z))
    fit = fit_calibration(points, k, camera_z=0.989)
    assert fit.yaw_deg == pytest.approx(3.0, abs=0.15)
    assert fit.tip_offset_m == pytest.approx(offset, abs=0.003)
    assert fit.max_error_m < 0.002


def test_fit_needs_three_points():
    k = Intrinsics(945, 945, 640, 360, 1280, 720)
    with pytest.raises(ValueError):
        fit_calibration([CalibrationPoint(0, 0, 0.1, 0, 0)] * 2, k, 0.989)


def test_camera_to_robot_is_pure(calibration):
    p = np.array([0.01, 0.02, 0.9])
    before = p.copy()
    camera_to_robot(p, calibration)
    assert np.array_equal(p, before)
