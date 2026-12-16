import pytest
from pydantic import ValidationError

from agent.models import (
    PICK_AND_PLACE_STEPS,
    Instruction,
    MissionResult,
    Plan,
    Scene,
)

SCENE_S1 = """
{
  "objects": [
    {"id": "cube_1", "type": "cube", "color": "blue", "size": "small",
     "pixel": {"u": 320, "v": 210}, "position": {"x": 0.15, "y": 0.20, "z": 0.03}},
    {"id": "cube_2", "type": "cube", "color": "red", "size": "small",
     "pixel": {"u": 400, "v": 180}},
    {"id": "cube_3", "type": "cube", "color": "yellow", "size": "small"}
  ],
  "platforms": [
    {"id": "tray_1", "color": "blue", "position": {"x": 0.30, "y": 0.15}}
  ]
}
"""

INSTRUCTION_S2 = """
{
  "action": "move_object",
  "object": {"type": "cube", "color": "yellow", "size": "large"},
  "destination": {"relative_position": "right"},
  "verification_required": true,
  "clarification_needed": null
}
"""

PLAN_S1 = """
{
  "actions": [
    {
      "object_id": "cube_1",
      "destination_id": "tray_1",
      "steps": ["approach_object", "open_gripper", "grasp_object", "lift_object",
                "move_to_destination", "lower_object", "release_object", "verify_result"],
      "waypoints": [
        {"label": "au-dessus du cube", "position": {"x": 0.15, "y": 0.20, "z": 0.12}, "gripper": "open"},
        {"label": "saisie", "position": {"x": 0.15, "y": 0.20, "z": 0.03}, "gripper": "closed"}
      ]
    }
  ]
}
"""

RESULT_S1 = """
{
  "status": "success",
  "attempts": 1,
  "last_error": null,
  "explanation": "J'ai vu un cube bleu et un plateau bleu, j'ai déplacé cube_1 sur tray_1, la nouvelle image le confirme."
}
"""


# --- un exemple valide par format ---------------------------------------------


def test_scene_example_is_valid():
    scene = Scene.model_validate_json(SCENE_S1)
    assert [o.color for o in scene.objects] == ["blue", "red", "yellow"]
    assert scene.objects[1].position is None
    assert scene.platforms[0].position.z is None


def test_instruction_example_is_valid():
    instruction = Instruction.model_validate_json(INSTRUCTION_S2)
    assert instruction.object.size == "large"
    assert instruction.destination.relative_position == "right"


def test_plan_example_is_valid():
    plan = Plan.model_validate_json(PLAN_S1)
    assert tuple(plan.actions[0].steps) == PICK_AND_PLACE_STEPS


def test_result_example_is_valid():
    result = MissionResult.model_validate_json(RESULT_S1)
    assert result.success


# --- consignes des scénarios ------------------------------------------------------


def test_s4_sort_by_size():
    instruction = Instruction.model_validate(
        {
            "action": "sort_objects",
            "rules": [
                {"object": {"size": "large", "quantity": "all"}, "destination": {"color": "red"}},
                {"object": {"size": "small", "quantity": "all"}, "destination": {"color": "blue"}},
            ],
        }
    )
    assert len(instruction.rules) == 2


def test_s5_closest_to_reference():
    instruction = Instruction.model_validate(
        {
            "action": "pick_object",
            "object": {
                "color": "blue",
                "spatial": {"relation": "closest_to", "reference": {"color": "yellow"}},
            },
        }
    )
    assert instruction.object.spatial.reference.color == "yellow"


def test_s6_third_left_of_last_yellow():
    instruction = Instruction.model_validate(
        {
            "action": "pick_object",
            "object": {
                "color": "blue",
                "spatial": {
                    "relation": "left_of",
                    "rank": 3,
                    "reference": {"color": "yellow", "spatial": {"relation": "last"}},
                },
            },
        }
    )
    assert instruction.object.spatial.rank == 3
    assert instruction.object.spatial.reference.spatial.relation == "last"


def test_s7_rule_with_exception():
    instruction = Instruction.model_validate(
        {
            "action": "sort_objects",
            "rules": [
                {
                    "object": {"size": "small", "quantity": "all"},
                    "destination": {"same_color_as_object": True},
                }
            ],
            "exceptions": [
                {
                    "object": {"color": "blue", "size": "small", "spatial": {"relation": "rightmost"}},
                    "destination": {"color": "yellow"},
                }
            ],
        }
    )
    assert instruction.exceptions[0].destination.color == "yellow"


def test_clarification_needs_no_target():
    instruction = Instruction.model_validate(
        {
            "action": "move_object",
            "clarification_needed": "J'ai vu deux cubes rouges, un petit et un grand. Lequel dois-je déplacer ?",
        }
    )
    assert instruction.object is None


# --- JSON incomplets ou inventés ---------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {"action": "move_object", "object": {"color": "blue"}},
        {"action": "pick_object"},
        {"action": "sort_objects", "rules": []},
        {"object": {"color": "blue"}, "destination": {"color": "blue"}},
        {"action": "move_object", "clarification_needed": "  "},
    ],
)
def test_incomplete_instruction_is_rejected(payload):
    with pytest.raises(ValidationError):
        Instruction.model_validate(payload)


def test_instruction_with_coordinates_is_rejected():
    with pytest.raises(ValidationError):
        Instruction.model_validate(
            {
                "action": "move_object",
                "object": {"color": "blue", "position": {"x": 0.1, "y": 0.2, "z": 0.0}},
                "destination": {"color": "blue"},
            }
        )


def test_unknown_color_is_rejected():
    with pytest.raises(ValidationError):
        Instruction.model_validate(
            {"action": "pick_object", "object": {"color": "green"}}
        )


def test_destination_needs_exactly_one_criterion():
    with pytest.raises(ValidationError):
        Instruction.model_validate(
            {
                "action": "move_object",
                "object": {"color": "blue"},
                "destination": {"color": "blue", "relative_position": "right"},
            }
        )


def test_relative_relation_needs_reference():
    with pytest.raises(ValidationError):
        Instruction.model_validate(
            {"action": "pick_object", "object": {"spatial": {"relation": "closest_to"}}}
        )


def test_scene_rejects_duplicate_ids():
    with pytest.raises(ValidationError):
        Scene.model_validate(
            {
                "objects": [{"id": "cube_1", "type": "cube"}],
                "platforms": [{"id": "cube_1", "color": "blue"}],
            }
        )


def test_scene_rejects_object_without_type():
    with pytest.raises(ValidationError):
        Scene.model_validate({"objects": [{"id": "cube_1", "color": "blue"}]})


def test_plan_rejects_waypoint_without_z():
    with pytest.raises(ValidationError):
        Plan.model_validate(
            {
                "actions": [
                    {
                        "object_id": "cube_1",
                        "steps": ["approach_object"],
                        "waypoints": [{"label": "au-dessus", "position": {"x": 0.1, "y": 0.2}}],
                    }
                ]
            }
        )


def test_plan_rejects_empty_actions():
    with pytest.raises(ValidationError):
        Plan.model_validate({"actions": []})


def test_failure_requires_error():
    with pytest.raises(ValidationError):
        MissionResult.model_validate(
            {"status": "failure", "attempts": 3, "explanation": "Le cube est tombé."}
        )


def test_clarification_result_has_no_attempt():
    with pytest.raises(ValidationError):
        MissionResult.model_validate(
            {
                "status": "clarification_needed",
                "attempts": 1,
                "explanation": "Consigne ambiguë.",
                "clarification_question": "Lequel des deux cubes rouges ?",
            }
        )
