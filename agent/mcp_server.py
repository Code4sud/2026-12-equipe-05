"""Serveur MCP du bras SO-101F.

Oreus Studio s'y connecte en HTTP. Les six outils sont ceux de ``Agent`` :
le modèle choisit un nom, et seul ce processus parle à la sandbox.

Lancement, depuis la racine du dépôt :

    .venv/bin/python -m agent.mcp_server

L'URL à coller dans Studio se termine par ``/mcp``. L'en-tête
``Authorization`` doit valoir ``Bearer`` suivi de ``MCP_TOKEN``.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from agent.agent import Agent, AgentError
from agent.models import Scene
from agent.perception import AlwaysSuccessVerifier, CameraSceneObserver
from robot.robot_api import SandboxClient
from verification import GraspChecker, SceneVerifier

_PATH = "/mcp"


class _Token(TokenVerifier):
    def __init__(self, token: str):
        self._token = token

    async def verify_token(self, token: str) -> AccessToken | None:
        if token != self._token:
            return None
        return AccessToken(token=token, client_id="oreus", scopes=["mcp"])


class FileSceneObserver:
    """Scène lue dans un fichier JSON. Réservé aux essais sans caméra."""

    def __init__(self, path: str):
        self._path = Path(path)

    def observe(self) -> Scene:
        return Scene.model_validate_json(self._path.read_text(encoding="utf-8"))


def build_agent() -> Agent:
    """Agent branché sur la sandbox. ``SCENE_FILE`` remplace les caméras pour un essai sans bras."""
    api = SandboxClient()
    scene_file = os.environ.get("SCENE_FILE", "").strip()
    if scene_file:
        # Scène figée : une vraie vérification conclurait toujours à l'échec.
        return Agent(
            api=api,
            observer=FileSceneObserver(scene_file),
            verifier=AlwaysSuccessVerifier(
                "Mouvement exécuté. Scène lue dans un fichier : pas de vérification visuelle."
            ),
        )
    observer = CameraSceneObserver(api)
    return Agent(api=api, observer=observer, verifier=SceneVerifier(api),
                 grasp_check=GraspChecker(api, observer))


def create_server(agent: Agent, token: str) -> MCPServer:
    """Serveur MCP dont chaque outil appelle ``agent.call_tool``."""
    server = MCPServer(
        "Bras SO-101",
        instructions=(
            "Outils du bras. N'envoie jamais de coordonnées. "
            "Passe la consigne de l'utilisateur dans move_robot.phrase."
        ),
        token_verifier=_Token(token),
        auth=AuthSettings(
            issuer_url="http://127.0.0.1",
            resource_server_url="http://127.0.0.1/mcp",
            required_scopes=[],
            validate_token_resource=False,
        ),
    )
    bridge = _Bridge(agent)

    @server.tool()
    def observe_scene() -> str:
        """Relit la scène. Renvoie les objets et les plateaux, jamais une image."""
        return bridge.call("observe_scene")

    @server.tool()
    def detect_objects() -> str:
        """Résumé des objets et des plateaux déjà vus, avec leur position en mètres."""
        return bridge.call("detect_objects")

    @server.tool()
    def move_robot(phrase: str = "", plan_id: str = "") -> str:
        """Exécute le plan calculé par le planificateur.

        phrase est la consigne de l'utilisateur, en français.
        plan_id ne sert que pour rejouer un plan déjà construit.
        N'envoie ni coordonnées, ni angles, ni trajectoire.
        """
        return bridge.move(phrase, plan_id)

    @server.tool()
    def control_gripper(state: str) -> str:
        """Ouvre ou ferme la pince. state vaut open ou closed, jamais un angle."""
        return bridge.call("control_gripper", {"state": state})

    @server.tool()
    def verify_result() -> str:
        """Confronte la scène à la consigne et rend le verdict."""
        return bridge.call("verify_result")

    @server.tool()
    def ask_clarification(question: str) -> str:
        """Pose une question et n'envoie aucun mouvement."""
        return bridge.call("ask_clarification", {"question": question})

    return server


class _Bridge:
    def __init__(self, agent: Agent):
        self._agent = agent
        self._lock = threading.Lock()

    def call(self, name: str, arguments: dict | None = None) -> str:
        with self._lock:
            try:
                result = self._agent.call_tool(name, arguments)
            except AgentError as exc:
                raise RuntimeError(str(exc)) from exc
        return json.dumps(result, ensure_ascii=False)

    def move(self, phrase: str, plan_id: str) -> str:
        """Enregistre la consigne avant le mouvement. Une question en attente bloque le bras."""
        with self._lock:
            if phrase.strip():
                try:
                    instruction = self._agent._read_consigne(phrase)  # noqa: SLF001
                except AgentError as exc:
                    raise RuntimeError(str(exc)) from exc
                if instruction.clarification_needed:
                    result = self._agent.call_tool(
                        "ask_clarification",
                        {"question": instruction.clarification_needed},
                    )
                    return json.dumps(result, ensure_ascii=False)
            arguments = {"plan_id": plan_id} if plan_id else None
            try:
                result = self._agent.call_tool("move_robot", arguments)
            except AgentError as exc:
                raise RuntimeError(str(exc)) from exc
        return json.dumps(result, ensure_ascii=False)


def http_app(agent: Agent, token: str):
    """Application HTTP. Le jeton est exigé sur ``/mcp``."""
    server = create_server(agent, token)
    return server.streamable_http_app(
        streamable_http_path=_PATH,
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )


def main() -> None:
    token = os.environ.get("MCP_TOKEN", "").strip()
    if not token:
        raise SystemExit("MCP_TOKEN manquant : ajoute-le dans .env, puis relance.")
    host = os.environ.get("MCP_HOST", "0.0.0.0")
    port = int(os.environ.get("MCP_PORT", "8000"))
    import uvicorn

    app = http_app(build_agent(), token)
    print(f"MCP en écoute sur http://{host}:{port}{_PATH}")
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
