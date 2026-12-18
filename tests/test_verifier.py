"""Tests de la vérification du résultat (issue #10).

Aucune sandbox : scènes fictives, faux client, et l'image réelle de la
caméra pince vide (``tests/fixtures/scenes/gripper_empty_rgb.png``) sur
laquelle on peint un cube tenu.

Les identifiants changent entre la scène d'avant et celle d'après, comme
avec la vraie vision : le vérificateur ne doit pas s'y fier.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import pytest

from agent.agent import Agent, process_instruction
from agent.models import (
    DestinationSelector,
    Instruction,
    ObjectSelector,
    Plan,
    Rule,
    Scene,
)
from agent.perception import StaticSceneObserver
from agent.planner import build_plan, plan_move, to_controller_steps
from config.settings import APPROACH_Z, GRASP_STEP_M, GRIPPER_GRASP, GRIPPER_OPEN, MAX_ATTEMPTS, PLACE_Z, SAFE_POSE
from robot.robot_api import MotionFailedError
from robot.robot_controller import execute_pick
from verification import (
    Check,
    GraspChecker,
    SceneVerifier,
    build_report,
    verify_grasp,
    verify_mission,
    verify_placement,
)

pytestmark = pytest.mark.usefixtures("mode_pose")

SCENES = Path(__file__).parent / "fixtures" / "scenes"
S1_PHRASE = "Dépose le cube bleu sur le plateau bleu"


# --- doublures ----------------------------------------------------------------


class FakeApi:
    """Faux SandboxClient : enregistre les commandes, sert une image de caméra pince."""

    def __init__(self, fail_with: Exception | None = None, gripper_png: bytes | None = None):
        self.calls: list[tuple] = []
        self.fail_with = fail_with
        self.gripper_png = gripper_png

    @property
    def motions(self) -> list[tuple]:
        return [c for c in self.calls if c[0] in ("move_pose", "move_gripper")]

    @property
    def gripper_values(self) -> list[float]:
        return [c[1]["gripper"] for c in self.calls if c[0] == "move_gripper"]

    @property
    def stops(self) -> int:
        return len([c for c in self.calls if c[0] == "stop"])

    def move_pose(self, x: float, y: float, z: float, wait: bool = True) -> dict:
        self.calls.append(("move_pose", {"x": x, "y": y, "z": z}))
        if self.fail_with:
            raise self.fail_with
        return {"success": True}

    def move_gripper(self, gripper: float, wait: bool = True) -> dict:
        self.calls.append(("move_gripper", {"gripper": gripper}))
        if self.fail_with:
            raise self.fail_with
        return {"success": True}

    def move_joints(self, wait: bool = True, **targets) -> dict:
        self.calls.append(("move_joints", targets))
        if self.fail_with:
            raise self.fail_with
        return {"success": True}

    def stop(self) -> None:
        self.calls.append(("stop", {}))

    def get_image(self, view: str) -> bytes:
        self.calls.append(("get_image", {"view": view}))
        if self.gripper_png is None:
            raise RuntimeError("caméra pince indisponible")
        return self.gripper_png


class ScriptedGraspCheck:
    """Contrôle de prise à verdicts figés, dans l'ordre."""

    def __init__(self, verdicts: list[bool]):
        self.verdicts = list(verdicts)
        self.calls = 0

    def __call__(self, action, before) -> Check:
        self.calls += 1
        ok = self.verdicts.pop(0) if self.verdicts else True
        return Check(ok, "objet dans la pince" if ok else "la caméra pince ne voit pas d'objet bleu")


def gripper_image(bgr: tuple[int, int, int] | None):
    """Image réelle de la pince vide, avec un carré coloré entre les mâchoires."""
    image = cv2.imread(str(SCENES / "gripper_empty_rgb.png"), cv2.IMREAD_COLOR)
    if bgr is not None:
        cv2.rectangle(image, (360, 420), (440, 500), bgr, -1)
    return image


def png(image) -> bytes:
    ok, buffer = cv2.imencode(".png", image)
    assert ok
    return buffer.tobytes()


BLUE_BGR = (220, 0, 0)
RED_BGR = (0, 0, 220)


def cube(id, color, size="small", x=0.2, y=0.0, z=0.0, on_tray=None) -> dict:
    data = {
        "id": id,
        "type": "cube",
        "color": color,
        "size": size,
        "position": {"x": x, "y": y, "z": z},
    }
    if on_tray:
        data["on_tray"] = on_tray
    return data


def tray(id, color, x=0.25, y=0.15) -> dict:
    return {"id": id, "color": color, "position": {"x": x, "y": y}}


def scene(objects, platforms) -> Scene:
    return Scene.model_validate({"objects": objects, "platforms": platforms})


# S1 : trois petits cubes, un plateau bleu.
S1_BEFORE = scene(
    [
        cube("cube_red_1", "red", y=0.10),
        cube("cube_blue_1", "blue", y=0.0),
        cube("cube_yellow_1", "yellow", y=-0.10),
    ],
    [tray("platform_blue_1", "blue")],
)

# Après le dépôt : le cube bleu est sur le plateau. La vision a renuméroté.
S1_DONE = scene(
    [
        cube("cube_red_1", "red", y=0.10),
        cube("cube_yellow_1", "yellow", y=-0.10),
        cube("cube_blue_1", "blue", x=0.25, y=0.15, on_tray="platform_blue_1"),
    ],
    [tray("platform_blue_1", "blue")],
)

# Dépôt volontairement à côté : 10 cm à droite du centre du plateau.
S1_BESIDE = scene(
    [
        cube("cube_red_1", "red", y=0.10),
        cube("cube_yellow_1", "yellow", y=-0.10),
        cube("cube_blue_1", "blue", x=0.25, y=0.05),
    ],
    [tray("platform_blue_1", "blue")],
)


def s1_move() -> Instruction:
    return Instruction(
        action="move_object",
        object=ObjectSelector(color="blue"),
        destination=DestinationSelector(color="blue"),
    )


def make_agent(observer, api=None, verifier=None, grasp_check=None) -> Agent:
    return Agent(
        api=api or FakeApi(),
        observer=observer,
        verifier=verifier or SceneVerifier(),
        grasp_check=grasp_check,
    )


# --- critères d'acceptation ----------------------------------------------------


def test_s1_cube_sur_le_plateau_renvoie_succes():
    agent = make_agent(StaticSceneObserver(S1_DONE, repeat=[S1_BEFORE, S1_DONE]))

    result = process_instruction(S1_PHRASE, agent)

    assert result.status == "success"
    assert result.attempts == 1


def test_depot_a_cote_du_plateau_renvoie_echec_sans_boucler():
    verifier = SceneVerifier()
    api = FakeApi()
    agent = make_agent(StaticSceneObserver(S1_BESIDE, repeat=[S1_BEFORE]), api=api, verifier=verifier)

    result = process_instruction(S1_PHRASE, agent)

    assert result.status == "failure"
    assert result.attempts == MAX_ATTEMPTS
    assert verifier.calls == MAX_ATTEMPTS, "au plus MAX_ATTEMPTS tentatives, puis arrêt"
    assert "absent du plateau bleu" in result.last_error
    assert "10.0 cm" in result.last_error


def test_compte_rendu_cite_couleur_destination_et_seconde_observation():
    agent = make_agent(StaticSceneObserver(S1_DONE, repeat=[S1_BEFORE, S1_DONE]))

    report = process_instruction(S1_PHRASE, agent).explanation

    assert "petit cube bleu" in report  # couleur choisie
    assert "vers le plateau bleu (platform_blue_1)" in report  # destination
    assert "Seconde observation : petit cube bleu vu sur le plateau bleu" in report
    assert report.endswith("Résultat : succès.")


def test_compte_rendu_d_echec_cite_l_ecart_mesure():
    result, facts = verify_mission(
        s1_move(), S1_BESIDE, before=S1_BEFORE, plan=build_plan(s1_move(), S1_BEFORE)
    )

    assert result.status == "failure"
    assert "Seconde observation : petit cube bleu absent du plateau bleu" in result.explanation
    assert result.explanation.endswith("Résultat : échec.")
    assert facts["checks"][0]["nearest_gap_m"] == pytest.approx(0.10)


def test_le_compte_rendu_ne_dit_que_les_faits_recus():
    facts = {
        "seen": {"objects": ["petit cube bleu"], "platforms": ["bleu"]},
        "chosen": [],
        "checks": [{"ok": True, "reason": "petit cube bleu vu sur le plateau bleu"}],
        "success": True,
    }
    assert build_report(facts) == (
        "Vu : 1 objet (petit cube bleu) et 1 plateau (bleu). "
        "Seconde observation : petit cube bleu vu sur le plateau bleu. "
        "Résultat : succès."
    )


# --- dépôt ---------------------------------------------------------------------


def test_depot_retrouve_le_plateau_par_couleur_et_position_pas_par_id():
    plan = build_plan(s1_move(), S1_BEFORE)
    renamed = S1_DONE.model_copy(
        update={
            "platforms": [S1_DONE.platforms[0].model_copy(update={"id": "platform_blue_9"})],
            "objects": [
                obj.model_copy(update={"on_tray": "platform_blue_9" if obj.on_tray else None})
                for obj in S1_DONE.objects
            ],
        }
    )

    check = verify_placement(plan.actions[0], S1_BEFORE, renamed, plan)

    assert check.ok, check.reason


def test_depot_sans_on_tray_se_juge_au_centre_du_plateau():
    plan = build_plan(s1_move(), S1_BEFORE)
    inside = scene(
        [cube("cube_blue_1", "blue", x=0.28, y=0.18)],  # 3 cm du centre, plateau de 5,3 cm
        [tray("platform_blue_1", "blue")],
    )
    assert verify_placement(plan.actions[0], S1_BEFORE, inside, plan).ok


def test_deux_cubes_identiques_vers_le_meme_plateau_doivent_y_etre_tous_les_deux():
    before = scene(
        [cube("cube_blue_1", "blue", y=0.05), cube("cube_blue_2", "blue", y=-0.05)],
        [tray("platform_blue_1", "blue", y=0.12)],
    )
    instruction = Instruction(
        action="move_object",
        object=ObjectSelector(color="blue", quantity="all"),
        destination=DestinationSelector(color="blue"),
    )
    plan = build_plan(instruction, before)
    one_left = scene(
        [
            cube("cube_blue_1", "blue", x=0.25, y=0.12, on_tray="platform_blue_1"),
            cube("cube_blue_2", "blue", y=-0.05),
        ],
        [tray("platform_blue_1", "blue", y=0.12)],
    )

    result, _ = verify_mission(instruction, one_left, before=before, plan=plan)

    assert result.status == "failure"


def test_plateau_disparu_est_un_echec():
    plan = build_plan(s1_move(), S1_BEFORE)
    no_tray = scene([cube("cube_blue_1", "blue", x=0.25, y=0.15)], [])
    check = verify_placement(plan.actions[0], S1_BEFORE, no_tray, plan)
    assert not check.ok
    assert "n'est plus visible" in check.reason


# --- tri ------------------------------------------------------------------------


SORT_BY_COLOR = Instruction(
    action="sort_objects",
    rules=[
        Rule(
            object=ObjectSelector(quantity="all"),
            destination=DestinationSelector(same_color_as_object=True),
        )
    ],
)
TRAYS = [
    tray("platform_red_1", "red", x=0.22, y=0.20),
    tray("platform_blue_1", "blue", x=0.25, y=0.0),
    tray("platform_yellow_1", "yellow", x=0.22, y=-0.20),
]


def test_tri_reussi_quand_chaque_cube_est_sur_son_plateau():
    sorted_scene = scene(
        [
            cube("cube_red_1", "red", x=0.22, y=0.20, on_tray="platform_red_1"),
            cube("cube_blue_1", "blue", x=0.25, y=0.0, on_tray="platform_blue_1"),
            cube("cube_yellow_1", "yellow", x=0.22, y=-0.20, on_tray="platform_yellow_1"),
        ],
        TRAYS,
    )
    result, _ = verify_mission(SORT_BY_COLOR, sorted_scene)
    assert result.status == "success"


def test_tri_rate_nomme_le_cube_mal_range():
    wrong = scene(
        [
            cube("cube_red_1", "red", x=0.25, y=0.0, on_tray="platform_blue_1"),
            cube("cube_blue_1", "blue", x=0.25, y=0.02, on_tray="platform_blue_1"),
        ],
        TRAYS,
    )
    result, _ = verify_mission(SORT_BY_COLOR, wrong)
    assert result.status == "failure"
    assert result.last_error == "cube_red_1 n'est pas sur le plateau rouge"


SORT_EXCEPT_RIGHTMOST = Instruction(
    action="sort_objects",
    rules=[
        Rule(
            object=ObjectSelector(size="small", quantity="all"),
            destination=DestinationSelector(same_color_as_object=True),
        )
    ],
    exceptions=[
        Rule(
            object=ObjectSelector(color="blue", size="small", spatial={"relation": "rightmost"}),
            destination=DestinationSelector(color="yellow"),
        )
    ],
)
# Plateau jaune à gauche, bleu à droite : après le tri, le cube bleu le plus
# à droite n'est plus le même qu'au départ.
EXCEPT_TRAYS = [tray("platform_yellow_1", "yellow", x=0.25, y=0.15), tray("platform_blue_1", "blue", x=0.25, y=-0.15)]
EXCEPT_BEFORE = scene(
    [cube("cube_blue_1", "blue", y=0.05), cube("cube_blue_2", "blue", y=-0.05)],
    EXCEPT_TRAYS,
)


def test_tri_avec_exception_resolue_sur_la_scene_de_depart():
    plan = build_plan(SORT_EXCEPT_RIGHTMOST, EXCEPT_BEFORE)
    assert {a.object_id: a.destination_id for a in plan.actions} == {
        "cube_blue_2": "platform_yellow_1",
        "cube_blue_1": "platform_blue_1",
    }
    after = scene(
        [
            cube("cube_blue_1", "blue", x=0.25, y=0.15, on_tray="platform_yellow_1"),
            cube("cube_blue_2", "blue", x=0.25, y=-0.15, on_tray="platform_blue_1"),
        ],
        EXCEPT_TRAYS,
    )

    result, _ = verify_mission(SORT_EXCEPT_RIGHTMOST, after, before=EXCEPT_BEFORE, plan=plan)

    assert result.status == "success", result.last_error


def test_tri_echoue_si_un_cube_a_disparu():
    before = scene(
        [cube("cube_red_1", "red", y=0.10), cube("cube_blue_1", "blue", y=-0.10)],
        TRAYS,
    )
    plan = build_plan(SORT_BY_COLOR, before)
    # Le cube rouge est tombé de la table : seul le bleu est vu, bien rangé.
    after = scene([cube("cube_blue_1", "blue", x=0.25, y=0.0, on_tray="platform_blue_1")], TRAYS)

    result, _ = verify_mission(SORT_BY_COLOR, after, before=before, plan=plan)

    assert result.status == "failure"
    assert "petit cube rouge absent du plateau rouge" in result.last_error


def test_tri_echoue_si_un_cube_deja_range_a_quitte_son_plateau():
    before = scene(
        [
            cube("cube_red_1", "red", x=0.22, y=0.20, on_tray="platform_red_1"),
            cube("cube_blue_1", "blue", y=-0.10),
        ],
        TRAYS,
    )
    plan = build_plan(SORT_BY_COLOR, before)
    assert [a.object_id for a in plan.actions] == ["cube_blue_1"]
    after = scene([cube("cube_blue_1", "blue", x=0.25, y=0.0, on_tray="platform_blue_1")], TRAYS)

    result, _ = verify_mission(SORT_BY_COLOR, after, before=before, plan=plan)

    assert result.status == "failure"
    assert "rouge absent du plateau rouge" in result.last_error


def test_tri_sans_scene_de_depart_refuse_un_cube_encore_tenu():
    held = scene(
        [
            cube("cube_red_1", "red", x=0.22, y=0.20, z=0.09, on_tray="platform_red_1"),
            cube("cube_blue_1", "blue", x=0.25, y=0.0, on_tray="platform_blue_1"),
        ],
        TRAYS,
    )
    result, _ = verify_mission(SORT_BY_COLOR, held)
    assert result.status == "failure"
    assert "cube_red_1 n'est pas posé" in result.last_error


# --- garde-fous du dépôt ----------------------------------------------------------


def test_cube_encore_dans_la_pince_au_dessus_du_plateau_n_est_pas_depose():
    plan = build_plan(s1_move(), S1_BEFORE)
    held = S1_DONE.model_copy(deep=True)
    held.objects[2].position.z = 0.09

    check = verify_placement(plan.actions[0], S1_BEFORE, held, plan)

    assert not check.ok
    assert "mais pas posé" in check.reason


@pytest.mark.parametrize("hidden", ["cube", "plateau"])
def test_cube_ou_plateau_en_partie_cache_ne_confirme_pas_le_depot(hidden):
    plan = build_plan(s1_move(), S1_BEFORE)
    seen = S1_DONE.model_copy(deep=True)
    (seen.objects[2] if hidden == "cube" else seen.platforms[0]).partial = True

    check = verify_placement(plan.actions[0], S1_BEFORE, seen, plan)

    assert not check.ok
    assert "en partie caché" in check.reason


def test_mauvais_cube_identique_deplace_est_un_echec():
    # Deux petits cubes bleus, consigne sur celui de droite : c'est l'autre qui part.
    before = scene(
        [cube("cube_blue_1", "blue", y=0.05), cube("cube_blue_2", "blue", y=-0.05)],
        [tray("platform_blue_1", "blue")],
    )
    instruction = Instruction(
        action="move_object",
        object=ObjectSelector(color="blue", spatial={"relation": "rightmost"}),
        destination=DestinationSelector(color="blue"),
    )
    plan = build_plan(instruction, before)
    assert plan.actions[0].object_id == "cube_blue_2"
    wrong = scene(
        [
            cube("cube_blue_1", "blue", y=-0.05),
            cube("cube_blue_2", "blue", x=0.25, y=0.15, on_tray="platform_blue_1"),
        ],
        [tray("platform_blue_1", "blue")],
    )

    result, _ = verify_mission(instruction, wrong, before=before, plan=plan)

    assert result.status == "failure"
    assert "cube_blue_2 est toujours à sa position de départ" in result.last_error


# --- saisie ----------------------------------------------------------------------


TARGET = S1_BEFORE.objects[1]  # cube_blue_1 en (0.2, 0.0)


def test_saisie_confirmee_par_la_camera_pince():
    check = verify_grasp(TARGET, gripper_rgb=gripper_image(BLUE_BGR))
    assert check.ok
    assert check.facts["gripper_camera"] == "blue"


def test_mauvais_objet_dans_la_pince():
    check = verify_grasp(TARGET, after=S1_BEFORE, gripper_rgb=gripper_image(RED_BGR))
    assert not check.ok
    assert "rouge au lieu de bleu" in check.reason


def test_pince_vide_et_cube_toujours_en_place_est_un_echec():
    check = verify_grasp(TARGET, after=S1_BEFORE, gripper_rgb=gripper_image(None))
    assert not check.ok
    assert "toujours à sa position de départ" in check.reason


def test_cube_parti_de_sa_position_de_depart_bras_hors_de_l_image():
    gone = scene([cube("cube_red_1", "red", y=0.10)], [tray("platform_blue_1", "blue")])
    assert verify_grasp(TARGET, after=gone, before=S1_BEFORE, view_clear=True).ok


def test_cube_absent_mais_bras_dans_l_image_n_est_pas_une_prise():
    # Le bras au-dessus du départ cache le cube : son absence ne prouve rien.
    hidden = scene([cube("cube_red_1", "red", y=0.10)], [tray("platform_blue_1", "blue")])
    for gripper in (None, gripper_image(None)):
        check = verify_grasp(TARGET, after=hidden, gripper_rgb=gripper, before=S1_BEFORE)
        assert not check.ok
        assert "le bras peut le cacher" in check.reason


def test_cube_pousse_a_cote_n_est_pas_saisi():
    pushed = scene(
        [cube("cube_red_1", "red", y=0.10), cube("cube_blue_1", "blue", x=0.24, y=0.0)],
        [tray("platform_blue_1", "blue")],
    )
    check = verify_grasp(TARGET, after=pushed, before=S1_BEFORE, view_clear=True)
    assert not check.ok
    assert "glissé de 4.0 cm" in check.reason
    assert not check.may_hold or "gripper_camera" not in check.facts


def test_voisin_identique_deja_la_n_est_pas_pris_pour_la_cible():
    # Deux petits cubes bleus à 2 cm : le voisin n'a pas bougé, la cible est soulevée.
    before = scene(
        [cube("cube_blue_1", "blue", y=0.0), cube("cube_blue_2", "blue", y=-0.02)],
        [tray("platform_blue_1", "blue")],
    )
    after = scene(
        [cube("cube_blue_1", "blue", y=-0.02), cube("cube_blue_2", "blue", x=0.2, y=0.0, z=0.09)],
        [tray("platform_blue_1", "blue")],
    )
    check = verify_grasp(before.objects[0], after=after, before=before)
    assert check.ok, check.reason
    assert "suit la pince" in check.reason


def test_voisin_de_taille_differente_n_est_pas_pris_pour_la_cible():
    before = scene(
        [cube("cube_blue_1", "blue", y=0.0), cube("cube_blue_2", "blue", "large", y=-0.02)],
        [tray("platform_blue_1", "blue")],
    )
    after = scene([cube("cube_blue_1", "blue", "large", y=-0.02)], [tray("platform_blue_1", "blue")])
    assert verify_grasp(before.objects[0], after=after, before=before, view_clear=True).ok


def test_cube_vu_plus_haut_qu_au_depart_suit_la_pince():
    lifted = scene([cube("cube_blue_1", "blue", x=0.205, y=0.0, z=0.09)], [])
    check = verify_grasp(TARGET, after=lifted)
    assert check.ok
    assert "suit la pince" in check.reason


def test_sans_aucune_observation_la_prise_n_est_pas_confirmee():
    assert not verify_grasp(TARGET).ok


def test_simple_saisie_verifiee_par_la_camera_pince():
    instruction = Instruction(action="pick_object", object=ObjectSelector(color="blue"))
    plan = build_plan(instruction, S1_BEFORE)
    verifier = SceneVerifier(api=FakeApi(gripper_png=png(gripper_image(BLUE_BGR))))

    result = verifier.verify(instruction, S1_BEFORE, before=S1_BEFORE, plan=plan)

    assert result.status == "success"
    assert "la caméra pince voit un objet bleu" in result.explanation


def test_grasp_checker_degage_la_vue_avant_de_se_fier_a_l_absence_du_cube():
    gone = scene([cube("cube_red_1", "red", y=0.10)], [tray("platform_blue_1", "blue")])
    plan = build_plan(s1_move(), S1_BEFORE)
    api = FakeApi(gripper_png=None)
    checker = GraspChecker(api, observer=StaticSceneObserver(gone))

    check = checker(plan.actions[0], S1_BEFORE)

    assert check.ok
    assert checker.checks == [check]
    assert any(call[0] == "move_joints" for call in api.calls), "bras sorti de l'image avant la photo"


def test_grasp_checker_vue_non_degagee_ne_confirme_pas_la_prise():
    gone = scene([cube("cube_red_1", "red", y=0.10)], [tray("platform_blue_1", "blue")])
    plan = build_plan(s1_move(), S1_BEFORE)
    api = FakeApi(fail_with=MotionFailedError(status="aborted", error_message="MoveIt failed"))
    checker = GraspChecker(api, observer=StaticSceneObserver(gone))

    check = checker(plan.actions[0], S1_BEFORE)

    assert not check.ok
    assert "le bras peut le cacher" in check.reason


# --- contrôle de prise dans l'agent ---------------------------------------------


def test_prise_confirmee_puis_depot():
    api = FakeApi()
    grasp = ScriptedGraspCheck([True])
    agent = make_agent(StaticSceneObserver(S1_DONE, repeat=[S1_BEFORE, S1_DONE]), api=api, grasp_check=grasp)

    result = process_instruction(S1_PHRASE, agent)

    assert result.status == "success"
    move = next(entry for entry in agent.journal if entry.name == "move_robot")
    assert move.result["steps"] == ["pick", "place"]
    assert move.result["grasp_checks"] == [
        {"object": "cube_blue_1", "ok": True, "reason": "objet dans la pince"}
    ]


def test_avec_controle_de_prise_le_bras_sort_de_l_image_apres_le_depot():
    api = FakeApi()
    agent = make_agent(
        StaticSceneObserver(S1_DONE, repeat=[S1_BEFORE, S1_DONE]), api=api, grasp_check=ScriptedGraspCheck([True])
    )

    assert process_instruction(S1_PHRASE, agent).status == "success"

    last_open = max(i for i, call in enumerate(api.calls) if call == ("move_gripper", {"gripper": GRIPPER_OPEN}))
    assert "move_joints" in [call[0] for call in api.calls[last_open:]], "vue dégagée avant la vérification"
    assert agent.scene is not None and agent.scene == S1_DONE


def test_prise_ratee_reessaie_avant_la_levee_et_le_depot():
    api = FakeApi()
    grasp = ScriptedGraspCheck([False, True])
    observer = StaticSceneObserver(S1_DONE, repeat=[S1_BEFORE, S1_DONE])
    agent = make_agent(observer, api=api, grasp_check=grasp)

    result = process_instruction(S1_PHRASE, agent)

    assert result.status == "success"
    assert result.attempts == 1
    assert grasp.calls == 2
    assert api.gripper_values == [GRIPPER_OPEN, GRIPPER_GRASP, GRIPPER_OPEN, GRIPPER_GRASP, GRIPPER_OPEN]
    close = api.calls.index(("move_gripper", {"gripper": GRIPPER_GRASP}))
    grasp_z = api.calls[close - 1][1]["z"]
    assert api.calls[close + 1] == ("move_gripper", {"gripper": GRIPPER_OPEN})
    # On remonte d'un pas de descente, sans dépasser la hauteur d'approche.
    assert api.calls[close + 2][1]["z"] == pytest.approx(min(APPROACH_Z, grasp_z + GRASP_STEP_M))
    assert api.calls[close + 3][1]["z"] == pytest.approx(grasp_z)
    assert api.calls[close + 4] == ("move_gripper", {"gripper": GRIPPER_GRASP})


def test_double_echec_sort_le_bras_de_l_image_et_termine_la_mission():
    api = FakeApi()
    observer = StaticSceneObserver(S1_DONE, repeat=[S1_BEFORE, S1_DONE])
    agent = make_agent(observer, api=api, grasp_check=ScriptedGraspCheck([False, False, True]))

    result = process_instruction(S1_PHRASE, agent)

    assert result.status == "failure"
    assert result.attempts == 1
    assert observer.calls == 1
    reopen = [i for i, call in enumerate(api.calls) if call == ("move_gripper", {"gripper": GRIPPER_OPEN})][2]
    assert api.calls[reopen + 1][1]["z"] == APPROACH_Z
    assert api.calls[reopen + 2] == ("move_pose", dict(zip(("x", "y", "z"), SAFE_POSE)))
    assert api.calls[reopen + 3][0] == "move_joints"


def test_prise_toujours_ratee_finit_en_echec_explicite():
    api = FakeApi()
    grasp = ScriptedGraspCheck([False] * 10)
    verifier = SceneVerifier()
    agent = make_agent(StaticSceneObserver(S1_BEFORE), api=api, verifier=verifier, grasp_check=grasp)

    result = process_instruction(S1_PHRASE, agent)

    assert result.status == "failure"
    assert result.attempts == 1
    assert grasp.calls == 2
    assert verifier.calls == 0, "rien n'a été déposé : rien à vérifier"
    assert result.last_error.startswith("prise ratée sur cube_blue_1")
    assert GRIPPER_OPEN in api.gripper_values  # pince rouverte après chaque échec


def test_mouvement_success_false_arrete_et_observe_a_nouveau():
    api = FakeApi(fail_with=MotionFailedError(status="aborted", error_message="MoveIt failed"))
    observer = StaticSceneObserver(S1_BEFORE)
    agent = make_agent(observer, api=api)

    result = process_instruction(S1_PHRASE, agent)

    assert result.status == "failure"
    assert result.attempts == MAX_ATTEMPTS
    assert api.stops >= MAX_ATTEMPTS
    # Une observation au départ, puis une avant chaque nouvelle tentative.
    assert observer.calls == MAX_ATTEMPTS


# --- S9 : précision avant toute action ---------------------------------------------


def test_s9_la_trace_montre_la_question_et_aucun_mouvement():
    ambiguous = scene(
        [cube("cube_red_1", "red", "small", y=0.05), cube("cube_red_2", "red", "large", y=-0.05)],
        [tray("platform_blue_1", "blue")],
    )
    api = FakeApi()
    verifier = SceneVerifier()
    agent = make_agent(StaticSceneObserver(ambiguous), api=api, verifier=verifier)

    result = process_instruction("Dépose le cube rouge sur le plateau bleu", agent)

    assert result.status == "clarification_needed"
    names = [entry.name for entry in agent.journal]
    assert "ask_clarification" in names
    assert not {"move_robot", "control_gripper", "verify_result"} & set(names)
    assert api.motions == []
    assert verifier.calls == 0


# --- 18 décembre, S9 seed 918 : bras rangé avec la balle encore en main ------------


class RefusesFirstDrop(FakeApi):
    """Refuse une fois la descente vers le plateau, objet tenu."""

    refused = False

    def move_pose(self, x, y, z, wait=True):
        if z == PLACE_Z and not self.refused:
            self.refused = True
            raise MotionFailedError(status="planning_failed", error_message="FAILURE")
        return super().move_pose(x=x, y=y, z=z, wait=wait)


def test_un_depot_refuse_est_repris_sans_ranger_le_bras():
    api = RefusesFirstDrop()
    grasp = ScriptedGraspCheck([True])
    agent = make_agent(StaticSceneObserver(S1_DONE, repeat=[S1_BEFORE, S1_DONE]), api=api, grasp_check=grasp)

    result = process_instruction(S1_PHRASE, agent)

    assert api.refused and result.status == "success" and result.attempts == 1
    assert grasp.calls == 1, "l'objet n'a pas été ressaisi"
    # Le bras ne part sur le côté qu'une fois l'objet lâché.
    release = max(i for i, call in enumerate(api.calls) if call == ("move_gripper", {"gripper": GRIPPER_OPEN}))
    assert "move_joints" not in [name for name, _ in api.calls[:release]]


@pytest.mark.parametrize("top, size, opening", [(0.005, "small", 30.0), (0.016, "large", 45.0)])
def test_une_grosse_balle_est_saisie_pince_grande_ouverte(top, size, opening):
    before = Scene.model_validate({
        "objects": [{"id": "ball_red_1", "type": "ball", "color": "red",
                     "position": {"x": 0.1927, "y": -0.2005, "z": top}}],
        "platforms": [{"id": "platform_red_1", "color": "red", "position": {"x": 0.3623, "y": -0.0929}}],
    })
    plan = Plan(actions=[plan_move(before.objects[0], before.platforms[0], before)])
    assert to_controller_steps(plan, before)[0]["size"] == size
    api = FakeApi()
    execute_pick(api, 0.19, -0.2, size=size)
    assert api.gripper_values[0] == opening
