"""Vision sur images enregistrées (tests/fixtures/scenes), sans sandbox."""

from pathlib import Path

import cv2
import numpy as np
import pytest

from agent.planner import _is_on
from vision.calibration import load_calibration, robot_to_pixel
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
CALIBRATION_IMAGES = Path(__file__).parent / "fixtures" / "calibration"
SMALL, LARGE = 0.025, 0.035


def render(cubes):
    """Image et profondeur synthétiques de cubes bleus (x, y, côté en m, angle en degrés)."""
    calibration = load_calibration()
    rgb = np.full((720, 1280, 3), 125, np.uint8)
    depth = np.full((720, 1280), 1009, np.uint16)
    tops = []
    for x, y, side, angle in cubes:
        c, s = np.cos(np.radians(angle)) * side / 2, np.sin(np.radians(angle)) * side / 2
        corners = [(x + i * c - j * s, y + i * s + j * c) for i, j in ((1, 1), (1, -1), (-1, -1), (-1, 1))]
        bottom, top = (
            np.array([robot_to_pixel(px, py, z, calibration)[:2] for px, py in corners], np.float32)
            for z in (-0.02, -0.02 + side)
        )
        outline = cv2.convexHull(np.vstack([bottom, top])).round().astype(np.int32)
        cv2.fillConvexPoly(rgb, outline, (130, 0, 0))
        cv2.fillConvexPoly(depth, outline, 995)
        tops.append((top.round().astype(np.int32), round(1009 - side * 1000)))
    for top, millimeters in tops:
        cv2.fillConvexPoly(rgb, top, (216, 0, 0))
        cv2.fillConvexPoly(depth, top, millimeters)
    centers = [robot_to_pixel(x, y, -0.02 + side, calibration)[:2] for x, y, side, _ in cubes]
    return rgb, depth, centers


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


def test_a_large_ball_is_not_a_large_cube():
    # Vue après trois dépôts, 18 décembre : la grosse balle jaune comptait comme un cube.
    objects = detect_cubes(*load("S9_seed6115"))
    assert sorted((o.type, o.color) for o in objects) == [
        ("ball", "red"), ("ball", "yellow"),
        ("cube", "blue"), ("cube", "blue"), ("cube", "blue"), ("cube", "yellow"),
    ]


@pytest.mark.parametrize("gap", [0.0, 0.001, 0.002, 0.005])
@pytest.mark.parametrize("sides", [(SMALL, SMALL), (LARGE, LARGE), (SMALL, LARGE), (SMALL,) * 3])
def test_touching_cubes_of_the_same_color_are_split(sides, gap):
    cubes, y = [], 0.10
    for side in sides:
        cubes.append((0.25, y + side / 2, side, 0))
        y += side + gap
    rgb, depth, centers = render(cubes)
    found = detect_cubes(rgb, depth)
    assert sorted(o.size for o in found) == sorted("large" if s == LARGE else "small" for s in sides)
    for u, v in centers:
        assert min(np.hypot(o.u - u, o.v - v) for o in found) < 3
    assert not any(o.partial for o in found)


def test_touching_cubes_are_split_without_depth():
    rgb, _, _ = render([(0.25, 0.10, SMALL, 0), (0.25, 0.126, SMALL, 0)])
    assert [o.size for o in detect_cubes(rgb)] == ["small", "small"]


@pytest.mark.parametrize("angle", [0, 15, 30, 45, 60])
@pytest.mark.parametrize("x, y", [(0.10, 0.25), (0.20, -0.25), (0.40, 0.20), (0.25, 0.0)])
def test_rotated_small_cube_is_never_a_ball(x, y, angle):
    rgb, depth, _ = render([(x, y, SMALL, angle)])
    assert summary(detect_cubes(rgb, depth)) == [("cube", "blue", "small")]


def test_partly_hidden_cubes_are_marked():
    # Deux bouts de cube bleu dépassent du plateau ; les autres cubes sont entiers.
    rgb = cv2.imread(str(CALIBRATION_IMAGES / "apresmidi_p2_rgb.png"), cv2.IMREAD_COLOR)
    scene, _, _ = observe(rgb)
    assert {o.id for o in scene.objects if o.partial} == {"cube_blue_1", "cube_blue_3"}


def test_half_hidden_large_cube_keeps_its_size():
    rgb, depth = load("S2")
    rgb[300:400, 895:960] = 220  # le bras couvre la moitié droite du grand bleu
    [blue] = [o for o in detect_cubes(rgb, depth) if o.color == "blue"]
    assert (blue.size, blue.partial) == ("large", True)


def test_partly_hidden_tray_is_marked():
    rgb, depth = load("S2")
    assert not any(t.partial for t in detect_trays(rgb, depth))
    rgb[300:460, 740:800] = 220  # bras sur le bord droit du plateau bleu
    scene, _, _ = observe(rgb, depth)
    assert [p.id for p in scene.platforms if p.partial] == ["platform_blue_1"]


@pytest.mark.parametrize("name, cube_id", [("S4", "cube_red_2"), ("S7", "cube_blue_2")])
def test_planner_agrees_with_vision_on_cubes_at_a_tray_edge(name, cube_id):
    rgb, depth = load(name)
    scene, _, _ = observe(rgb, depth, load_calibration())
    cube = next(o for o in scene.objects if o.id == cube_id)
    assert cube.on_tray is not None
    assert [p.id for p in scene.platforms if _is_on(cube, p)] == [cube.on_tray]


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


@pytest.mark.parametrize("corner", [(500, 420), (600, 500), (150, 420)])
def test_cube_on_the_table_beside_empty_jaws_is_not_a_grasp(corner):
    gripper = cv2.imread(str(SCENES / "gripper_empty_rgb.png"), cv2.IMREAD_COLOR)
    u, v = corner
    cv2.rectangle(gripper, (u, v), (u + 60, v + 50), (220, 0, 0), -1)
    assert object_in_gripper(gripper) == (False, None)


def test_colored_object_between_jaws_is_seen():
    gripper = cv2.imread(str(SCENES / "gripper_empty_rgb.png"), cv2.IMREAD_COLOR)
    cv2.rectangle(gripper, (360, 420), (440, 500), (0, 0, 220), -1)  # carré rouge (BGR)
    assert object_in_gripper(gripper) == (True, "red")


def test_cube_dans_l_ombre_d_un_montant_n_est_pas_partiel():
    # Capture réelle (S1, seed 1878) : l'ombre douce d'un montant du cadre
    # assombrit la face supérieure du cube bleu (186 → 168). Avec un seuil de
    # 85 %, la face tombait à 451 px et le cube était refusé comme « caché ».
    rgb = decode_rgb((SCENES / "ombre_S1_rgb.png").read_bytes())
    depth = decode_depth((SCENES / "ombre_S1_depth.png").read_bytes())
    cubes = {d.color: d for d in detect_cubes(rgb, depth) if d.type == "cube"}
    bleu = cubes["blue"]
    assert not bleu.partial
    assert bleu.size == "small"
    assert 500 <= bleu.area_px <= 700
    assert abs(bleu.u - 915) <= 4 and abs(bleu.v - 534) <= 4
