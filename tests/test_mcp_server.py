import json

import pytest
from starlette.testclient import TestClient

from pathlib import Path

from agent.agent import Agent
from agent.mcp_server import _Bridge, http_app
from agent.models import Scene
from agent.perception import AlwaysSuccessVerifier, CameraSceneObserver, StaticSceneObserver

pytestmark = pytest.mark.usefixtures("mode_pose")


class FakeRobot:
    def __init__(self):
        self.moves = []

    def move_pose(self, x, y, z, wait=True):
        self.moves.append((x, y, z))

    def move_gripper(self, gripper, wait=True):
        self.moves.append(("gripper", gripper))

    def move_joints(self, wait=True, **targets):
        self.moves.append(("joints", targets))

    def stop(self):
        self.moves.append("stop")


SCENE = Scene.model_validate(
    {
        "objects": [
            {
                "id": "cube_blue",
                "type": "cube",
                "color": "blue",
                "size": "small",
                "position": {"x": 0.20, "y": 0.0, "z": 0.0},
            }
        ],
        "platforms": [{"id": "tray_blue", "color": "blue", "position": {"x": 0.25, "y": 0.15}}],
    }
)

TOKEN = "secret-de-test"
HEADERS = {
    "Authorization": f"Bearer {TOKEN}",
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}


def _app():
    agent = Agent(api=FakeRobot(), observer=StaticSceneObserver(SCENE), verifier=AlwaysSuccessVerifier())
    return http_app(agent, TOKEN)


def _rpc(client, method, params, request_id=1):
    response = client.post(
        "/mcp",
        headers=HEADERS,
        json={"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
    )
    assert response.status_code == 200, response.text
    return response.json()


class _Images:
    def __init__(self, folder: Path):
        self._folder = folder

    def get_image(self, view: str) -> bytes:
        name = "S1_rgb.png" if view == "top_rgb" else "S1_depth.png"
        return (self._folder / name).read_bytes()


def test_camera_observer_reads_the_s1_photo():
    folder = Path(__file__).parent / "fixtures" / "scenes"
    scene = CameraSceneObserver(_Images(folder)).observe()
    colors = {obj.color for obj in scene.objects}
    assert "blue" in colors
    assert scene.platforms
    assert all(obj.position is not None for obj in scene.objects)


def test_missing_token_is_refused():
    with TestClient(_app()) as client:
        response = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert response.status_code == 401


def test_tools_are_listed_and_move_robot_runs_the_plan():
    with TestClient(_app()) as client:
        _rpc(
            client,
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "0"},
            },
        )
        listed = _rpc(client, "tools/list", {}, request_id=2)
        names = sorted(tool["name"] for tool in listed["result"]["tools"])
        assert names == [
            "ask_clarification",
            "control_gripper",
            "detect_objects",
            "move_robot",
            "observe_scene",
            "verify_result",
        ]

        called = _rpc(
            client,
            "tools/call",
            {"name": "move_robot", "arguments": {"phrase": "Dépose le cube bleu sur le plateau bleu."}},
            request_id=3,
        )

    payload = json.loads(called["result"]["content"][0]["text"])
    assert payload["executed"] == 2
    assert called["result"]["isError"] is False


def test_a_new_phrase_gets_its_own_plan_on_a_new_photo():
    def scene(blue_y, red_y):
        def cube(color, y):
            return {
                "id": f"cube_{color}",
                "type": "cube",
                "color": color,
                "size": "small",
                "position": {"x": 0.25, "y": y, "z": 0.0},
            }

        trays = [
            {"id": f"tray_{color}", "color": color, "position": {"x": 0.25, "y": y}}
            for color, y in (("blue", 0.15), ("red", -0.15))
        ]
        return Scene.model_validate({"objects": [cube("blue", blue_y), cube("red", red_y)], "platforms": trays})

    robot = FakeRobot()
    observer = StaticSceneObserver(scene(0.05, 0.0), repeat=[scene(0.05, -0.05), scene(0.05, 0.0)])
    agent = Agent(api=robot, observer=observer, verifier=AlwaysSuccessVerifier())
    bridge = _Bridge(agent)

    bridge.move("Dépose le cube bleu sur le plateau bleu.", "")
    assert agent.plan.actions[0].object_id == "cube_blue"
    first_id = agent.plan_id
    bridge.move("Dépose le cube rouge sur le plateau rouge.", "")
    assert agent.plan.actions[0].object_id == "cube_red"
    assert agent.plan.actions[0].waypoints[0].position.y == 0.0, "position de la dernière photo"
    with pytest.raises(RuntimeError, match="plan inconnu"):
        bridge.move("", first_id)
