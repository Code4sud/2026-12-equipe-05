import json

import pytest

from agent.memory import ConversationMemory
from agent.models import Instruction, Scene
from agent.nlp_parser import InstructionParseError, detect_ambiguity, parse_instruction

SCENE_S1 = Scene.model_validate(
    {
        "objects": [
            {"id": "cube_blue", "type": "cube", "color": "blue", "size": "small"},
            {"id": "cube_red", "type": "cube", "color": "red", "size": "small"},
            {"id": "cube_yellow", "type": "cube", "color": "yellow", "size": "small"},
        ],
        "platforms": [{"id": "tray_blue", "color": "blue"}],
    }
)

TWO_REDS = Scene.model_validate(
    {
        "objects": [
            {"id": "red_small", "type": "cube", "color": "red", "size": "small"},
            {"id": "red_large", "type": "cube", "color": "red", "size": "large"},
        ],
        "platforms": [{"id": "tray_blue", "color": "blue"}],
    }
)


class ScriptedModel:
    """Réponses figées, dans l'ordre. Aucun appel réseau."""

    def __init__(self, replies: list[str]):
        self.replies = list(replies)
        self.prompts: list[str] = []

    def complete(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self.replies:
            raise AssertionError("le modèle n'a plus de réponse figée")
        return self.replies.pop(0)


# --- les sept consignes du défi, sans modèle ---------------------------------


def test_s1_blue_cube_on_blue_tray():
    instruction = parse_instruction("Dépose le cube bleu sur le plateau bleu.")
    assert instruction.action == "move_object"
    assert instruction.object.color == "blue"
    assert instruction.destination.color == "blue"
    assert instruction.clarification_needed is None


def test_s2_large_yellow_on_the_right():
    instruction = parse_instruction("Dépose le grand cube jaune sur le plateau de droite.")
    assert instruction.object.color == "yellow"
    assert instruction.object.size == "large"
    assert instruction.destination.relative_position == "right"


def test_s3_sort_by_color():
    instruction = parse_instruction("Range tous les cubes sur les plateaux de même couleur.")
    assert instruction.action == "sort_objects"
    assert instruction.rules[0].object.quantity == "all"
    assert instruction.rules[0].destination.same_color_as_object is True


def test_s4_sort_by_size():
    instruction = parse_instruction(
        "Mets les grands cubes sur le plateau rouge et les petits sur le bleu."
    )
    assert [rule.object.size for rule in instruction.rules] == ["large", "small"]
    assert [rule.destination.color for rule in instruction.rules] == ["red", "blue"]


def test_s5_closest_blue_to_yellow():
    instruction = parse_instruction("Prends le cube bleu situé le plus près du cube jaune.")
    assert instruction.action == "pick_object"
    assert instruction.object.color == "blue"
    assert instruction.object.spatial.relation == "closest_to"
    assert instruction.object.spatial.reference.color == "yellow"
    assert instruction.destination is None


def test_s6_third_blue_left_of_last_yellow():
    instruction = parse_instruction(
        "Prends le troisième cube bleu à gauche du dernier jaune."
    )
    spatial = instruction.object.spatial
    assert spatial.relation == "left_of"
    assert spatial.rank == 3
    assert spatial.reference.color == "yellow"
    assert spatial.reference.spatial.relation == "last"


def test_s7_rule_with_exception():
    instruction = parse_instruction(
        "Range les petits cubes par couleur, sauf le bleu le plus à droite "
        "qui va sur le plateau jaune."
    )
    assert instruction.rules[0].destination.same_color_as_object is True
    exception = instruction.exceptions[0]
    assert exception.object.color == "blue"
    assert exception.object.spatial.relation == "rightmost"
    assert exception.destination.color == "yellow"


# --- scène réelle --------------------------------------------------------------


def test_two_red_cubes_ask_which_one():
    raw = parse_instruction("Déplace le cube rouge.")
    instruction = detect_ambiguity(raw, TWO_REDS)
    assert instruction.clarification_needed == (
        "J'ai vu deux cubes rouges, un petit et un grand. Lequel dois-je déplacer ?"
    )
    assert instruction.object.color == "red"


def test_missing_green_cube_is_said_and_not_planned():
    instruction = parse_instruction("Dépose le cube vert sur le plateau bleu.")
    checked = detect_ambiguity(instruction, SCENE_S1)
    assert "vert" in checked.clarification_needed
    assert checked.object is None


def test_one_blue_cube_needs_no_question():
    instruction = detect_ambiguity(
        parse_instruction("Dépose le cube bleu sur le plateau bleu."),
        SCENE_S1,
    )
    assert instruction.clarification_needed is None


def test_missing_platform_is_reported():
    instruction = detect_ambiguity(
        parse_instruction("Dépose le cube rouge sur le plateau jaune."),
        SCENE_S1,
    )
    assert instruction.clarification_needed == "Je ne vois pas de plateau jaune."


# --- mémoire --------------------------------------------------------------------


def test_followup_completes_the_pending_object():
    memory = ConversationMemory()
    memory.add_user("Déplace le cube rouge.")
    asked = detect_ambiguity(parse_instruction("Déplace le cube rouge."), TWO_REDS)
    memory.remember(asked)

    completed = memory.resolve("le grand")
    checked = detect_ambiguity(completed, TWO_REDS)

    assert checked.object.color == "red"
    assert checked.object.size == "large"
    assert checked.clarification_needed == "Où dois-je le déposer ?"
    assert [turn.role for turn in memory.turns] == ["user", "agent", "user"]


def test_second_followup_sets_the_destination():
    memory = ConversationMemory()
    asked = detect_ambiguity(parse_instruction("Déplace le cube rouge."), TWO_REDS)
    memory.remember(asked)
    still_open = detect_ambiguity(memory.resolve("le grand"), TWO_REDS)
    memory.remember(still_open)

    placed = memory.resolve("sur le plateau bleu")
    checked = detect_ambiguity(placed, TWO_REDS)
    assert checked.destination.color == "blue"
    assert checked.clarification_needed is None


# --- modèle, réponses figées -----------------------------------------------------


def test_model_json_is_accepted_without_network():
    payload = {
        "action": "move_object",
        "object": {"color": "blue"},
        "destination": {"color": "blue"},
    }
    model = ScriptedModel(["```json\n" + json.dumps(payload) + "\n```"])
    instruction = parse_instruction("Dépose le cube bleu sur le plateau bleu.", model)
    assert instruction.object.color == "blue"
    assert model.prompts and "Consigne :" in model.prompts[0]


def test_invalid_json_is_retried_once():
    valid = json.dumps(
        {
            "action": "pick_object",
            "object": {"color": "blue", "spatial": {"relation": "rightmost"}},
        }
    )
    model = ScriptedModel(["pas du json", valid])
    instruction = parse_instruction("Prends le cube bleu le plus à droite.", model)
    assert instruction.object.spatial.relation == "rightmost"
    assert len(model.prompts) == 2
    assert "refusée" in model.prompts[1]


def test_coordinates_invented_by_the_model_are_rejected():
    invented = json.dumps(
        {
            "action": "move_object",
            "object": {"color": "blue", "x": 0.1},
            "destination": {"color": "blue"},
        }
    )
    model = ScriptedModel([invented, invented])
    with pytest.raises(InstructionParseError):
        parse_instruction("Dépose le cube bleu sur le plateau bleu.", model)
    assert len(model.prompts) == 2


def test_frozen_replies_cover_the_seven_phrases():
    phrases = [
        "Dépose le cube bleu sur le plateau bleu.",
        "Dépose le grand cube jaune sur le plateau de droite.",
        "Range tous les cubes sur les plateaux de même couleur.",
        "Mets les grands cubes sur le plateau rouge et les petits sur le bleu.",
        "Prends le cube bleu situé le plus près du cube jaune.",
        "Prends le troisième cube bleu à gauche du dernier jaune.",
        "Range les petits cubes par couleur, sauf le bleu le plus à droite qui va sur le plateau jaune.",
    ]
    frozen = [parse_instruction(phrase).model_dump_json() for phrase in phrases]
    model = ScriptedModel(frozen)
    for phrase, expected in zip(phrases, frozen):
        got = parse_instruction(phrase, model)
        assert got == Instruction.model_validate_json(expected)
