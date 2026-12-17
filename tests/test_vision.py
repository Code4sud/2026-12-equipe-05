"""Vision sur images enregistrées (tests/fixtures/scenes), sans sandbox."""

from pathlib import Path

import cv2
import numpy as np
import pytest

from vision.calibration import load_calibration
from vision.vision import (
    SIZE_AREA_THRESHOLD_PX,
    decode_depth,
    decode_rgb,
    depth_at,
    detect_color,
    detect_cubes,
    detect_size,
    detect_trays,
    object_in_gripper,
    observe,
)

SCENES = Path(__file__).parent / "fixtures" / "scenes"


def load(name: str):
    rgb = cv2.imread(str(SCENES / f"{name}_rgb.png"), cv2.IMREAD_COLOR)
    depth = cv2.imread(str(SCENES / f"{name}_depth.png"), cv2.IMREAD_UNCHANGED)
    return rgb, depth


def summary(objects):
    return sorted((o.type, o.color, o.size) for o in objects)


def test_decode_png_from_api_bytes():
    rgb = decode_rgb((SCENES / "S1_rgb.png").read_bytes())
    depth = decode_depth((SCENES / "S1_depth.png").read_bytes())
    assert rgb.shape == (720, 1280, 3)
    assert depth.shape == (720, 1280) and depth.dtype == np.uint16


def test_decode_depth_refuses_8_bit_png():
    with pytest.raises(ValueError):
        decode_depth((SCENES / "S1_rgb.png").read_bytes())


def test_depth_is_aligned_with_rgb_and_in_meters():
    _, depth = load("S1")
    assert depth_at(depth, 300, 100) == pytest.approx(1.009)  # table
    # Dessus du petit cube bleu, au même pixel que dans le RGB.
    assert depth_at(depth, 491, 435) == pytest.approx(0.984)


def test_s1_three_cubes_and_light_blue_tray():
    rgb, depth = load("S1")
    assert summary(detect_cubes(rgb, depth)) == [
        ("cube", "blue", "small"),
        ("cube", "red", "small"),
        ("cube", "yellow", "small"),
    ]
    trays = detect_trays(rgb)
    assert [t.color for t in trays] == ["blue"]


def test_s2_large_and_small_yellow_are_distinguished():
    rgb, depth = load("S2")
    yellow = [o for o in detect_cubes(rgb, depth) if o.color == "yellow"]
    assert sorted(o.size for o in yellow) == ["large", "small"]
    large = next(o for o in yellow if o.size == "large")
    small = next(o for o in yellow if o.size == "small")
    # La profondeur confirme : grand cube plus haut (3,5 cm contre 2,5 cm).
    assert large.depth_m < small.depth_m
    assert sorted(t.color for t in detect_trays(rgb)) == ["blue", "red", "yellow"]


@pytest.mark.parametrize("name, blues", [("S5", 3), ("S6", 4)])
def test_several_blue_cubes_each_have_their_own_center(name, blues):
    rgb, depth = load(name)
    blue = [o for o in detect_cubes(rgb, depth) if o.color == "blue"]
    assert len(blue) == blues
    centers = [(o.u, o.v) for o in blue]
    assert len(set(centers)) == blues
    for i, (u1, v1) in enumerate(centers):
        for u2, v2 in centers[i + 1 :]:
            assert np.hypot(u1 - u2, v1 - v2) > 20


@pytest.mark.parametrize(
    "name, expected",
    [
        ("S3", {("cube", "blue", "small"): 2, ("cube", "red", "small"): 2, ("cube", "yellow", "small"): 2}),
        ("S4", {"large": 3, "small": 3}),
        ("S7", {("cube", "blue", "small"): 3, ("cube", "red", "small"): 2,
                ("cube", "yellow", "small"): 2, ("cube", "red", "large"): 1}),
    ],
)
def test_scene_inventories(name, expected):
    rgb, depth = load(name)
    objects = detect_cubes(rgb, depth)
    if "large" in expected:
        counts = {s: sum(o.size == s for o in objects) for s in ("large", "small")}
    else:
        counts = {}
        for key in summary(objects):
            counts[key] = counts.get(key, 0) + 1
    assert counts == expected


@pytest.mark.parametrize("name, color", [("S9", "red"), ("S9_seed7", "yellow")])
def test_balls_are_not_cubes(name, color):
    rgb, depth = load(name)
    objects = detect_cubes(rgb, depth)
    balls = [o for o in objects if o.type == "ball"]
    assert len(balls) == 2
    assert {b.color for b in balls} == {color}
    assert all(b.size is None for b in balls)


def test_cubes_already_on_a_tray():
    rgb, depth = load("S9")
    scene, objects, _ = observe(rgb, depth)
    on_tray = {o.id: o.on_tray for o in objects if o.on_tray}
    assert len(on_tray) == 3
    assert set(on_tray.values()) == {"platform_red_1", "platform_yellow_1", "platform_blue_1"}
    # Le cube posé ne fait pas disparaître le plateau.
    assert len(scene.platforms) == 3


def test_ids_are_stable_and_left_to_right():
    rgb, depth = load("S6")
    first, objects, _ = observe(rgb, depth)
    second, _, _ = observe(rgb, depth)
    assert first == second
    blues = sorted((o for o in objects if o.color == "blue"), key=lambda o: o.u)
    assert [o.id for o in blues] == ["cube_blue_1", "cube_blue_2", "cube_blue_3", "cube_blue_4"]


def test_scene_positions_with_calibration():
    rgb, depth = load("S1")
    scene, _, _ = observe(rgb, depth, load_calibration())
    by_color = {o.color: o for o in scene.objects}
    # Bleu à gauche de l'image → y positif ; jaune à droite → y négatif.
    assert by_color["blue"].position.y > 0 > by_color["yellow"].position.y
    for obj in scene.objects:
        # Dessus d'un petit cube : 2,5 cm au-dessus de la table (z = -0,02).
        assert obj.position.z == pytest.approx(0.005, abs=0.003)
        assert 0.05 < obj.position.x < 0.45
    assert scene.platforms[0].position.z is None


def test_scene_without_calibration_has_no_position():
    rgb, depth = load("S1")
    scene, _, _ = observe(rgb, depth)
    assert all(o.position is None and o.pixel is not None for o in scene.objects)


def test_detect_color_and_size_helpers():
    pixels = np.array([[120, 254, 216]] * 10 + [[30, 254, 216]] * 3, np.uint8)
    assert detect_color(pixels) == "blue"
    assert detect_color(np.array([[0, 0, 128]], np.uint8)) is None  # table grise
    assert detect_size(576) == "small"
    assert detect_size(1089) == "large"
    assert 623 < SIZE_AREA_THRESHOLD_PX < 1089


def test_empty_gripper_holds_nothing():
    gripper = cv2.imread(str(SCENES / "gripper_empty_rgb.png"), cv2.IMREAD_COLOR)
    assert object_in_gripper(gripper) == (False, None)


def test_colored_object_between_jaws_is_seen():
    gripper = cv2.imread(str(SCENES / "gripper_empty_rgb.png"), cv2.IMREAD_COLOR)
    cv2.rectangle(gripper, (360, 420), (440, 500), (0, 0, 220), -1)  # carré rouge (BGR)
    assert object_in_gripper(gripper) == (True, "red")
