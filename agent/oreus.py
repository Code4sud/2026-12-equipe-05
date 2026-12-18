"""Adaptateur de l'API d'inférence Oreus (issue #8).

Référence : https://docs.oreus.ai/en/docs/api
Route : ``POST /api/v1/external/inference/chat/completions``.

Une clé de modèle accepte le corps OpenAI, y compris ``tools`` : c'est
celle qu'il faut pour cette boucle. Une clé d'agent ignore ``tools`` et
ne lit que ``messages``, ``model``, ``stream`` et ``files``.

``OREUS_BASE_URL`` est l'hôte (``https://app.oreus.ai``), ou déjà le
préfixe d'inférence. La clé et l'identifiant du modèle viennent de
l'environnement. Rien de secret n'est écrit dans le dépôt.
"""

from __future__ import annotations

import json
from typing import Any

import requests

from agent.agent import TOOL_SCHEMAS, ToolCall, ToolCallingModel
from config.settings import OREUS_API_KEY, OREUS_BASE_URL, OREUS_HTTP_TIMEOUT, OREUS_MODEL


# Préfixe documenté. L'hôte seul reçoit ce chemin ; un préfixe déjà complet non.
_INFERENCE_PREFIX = "/api/v1/external/inference"


class OreusError(RuntimeError):
    """Le service Oreus n'a pas répondu, ou a répondu hors du format attendu."""


def chat_completions_url(base_url: str) -> str:
    """URL de chat completions à partir de l'hôte ou d'un préfixe déjà précis."""
    base = base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    if base.endswith((_INFERENCE_PREFIX, "/v1", "/openai")):
        return f"{base}/chat/completions"
    return f"{base}{_INFERENCE_PREFIX}/chat/completions"


def post_chat_completion(session, url: str, api_key: str, payload: dict[str, Any], timeout: float) -> dict:
    """Transport commun des API compatibles OpenAI."""
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        response = session.post(url, json=payload, headers=headers, timeout=timeout)
    except requests.Timeout as exc:
        raise OreusError("Délai de réponse dépassé.") from exc
    except requests.RequestException as exc:
        raise OreusError("Service injoignable.") from exc
    if response.status_code >= 400:
        raise OreusError(f"Le service a répondu HTTP {response.status_code}.")
    try:
        data = response.json()
        if not isinstance(data["choices"][0]["message"], dict):
            raise TypeError
        return data
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise OreusError("Réponse du service incompatible avec le format OpenAI.") from exc


class OreusToolModel:
    """Adaptateur « tools » d'une API compatible OpenAI pour Oreus.

    Implémente ``ToolCallingModel`` : il reçoit l'historique de la mission et
    les schémas d'outils, et renvoie soit un appel d'outil, soit un message
    final. Il ne connaît que l'URL du service du modèle.
    """

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        session: requests.Session | None = None,
    ):
        self.base_url = (base_url or OREUS_BASE_URL or "").rstrip("/")
        self.api_key = api_key or OREUS_API_KEY
        self.model = model or OREUS_MODEL
        self.timeout = timeout or OREUS_HTTP_TIMEOUT
        self._session = session or requests.Session()
        if not self.base_url or not self.model:
            raise OreusError(
                "Oreus non configuré : renseigne OREUS_BASE_URL et OREUS_MODEL "
                "(et OREUS_API_KEY si le service en demande une)."
            )

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.model)

    # --- ToolCallingModel ---------------------------------------------------

    def next_step(
        self,
        history: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> ToolCall | str:
        payload = {
            "model": self.model,
            "messages": self._messages(history),
            "tools": [
                {"type": "function", "function": self._function(schema)}
                for schema in (tools or TOOL_SCHEMAS)
            ],
            "tool_choice": "none" if tools == [] else "auto",
        }
        message = self._post(payload)

        content = message.get("content")
        text = content.strip() if isinstance(content, str) else ""
        calls = message.get("tool_calls") or []
        if calls:
            call = calls[0]
            fn = call.get("function") or {}
            name = fn.get("name") or ""
            if not name:
                raise OreusError("appel d'outil Oreus sans nom")
            return ToolCall(name=name, arguments=_loads(fn.get("arguments")), content=text)
        return text

    # --- transport ----------------------------------------------------------

    def _messages(self, history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Historique au format OpenAI.

        Un résultat d'outil reprend le ``tool_call_id`` de l'appel assistant
        qui le précède. Un identifiant inventé à partir du nom de l'outil
        est refusé par l'API.
        """
        messages: list[dict[str, Any]] = []
        for entry in history:
            role = entry.get("role")
            if role == "tool":
                call_id = entry.get("tool_call_id")
                if not call_id:
                    raise OreusError("résultat d'outil sans tool_call_id")
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(call_id),
                        "content": str(entry.get("content", "")),
                    }
                )
            elif role == "assistant" and entry.get("tool_calls"):
                messages.append(
                    {
                        "role": "assistant",
                        "content": entry.get("content") or None,
                        "tool_calls": entry["tool_calls"],
                    }
                )
            elif role in ("system", "user", "assistant"):
                messages.append({"role": role, "content": str(entry.get("content", ""))})
        return messages

    def _function(self, schema: dict[str, Any]) -> dict[str, Any]:
        return {
            "name": schema["name"],
            "description": schema.get("description", ""),
            "parameters": schema.get("input_schema", {"type": "object", "properties": {}}),
        }

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = post_chat_completion(
            self._session, chat_completions_url(self.base_url), self.api_key, payload, self.timeout
        )
        return data["choices"][0]["message"]


class OreusLanguageModel:
    """Adaptateur « prompt → texte » pour ``parse_instruction`` (``LanguageModel``).

    Sert au chemin compréhension quand Oreus ne pilote pas les outils : le
    modèle ne produit alors que le JSON de l'objectif, sans coordonnées.
    """

    def __init__(self, model: OreusToolModel | None = None, **kwargs: Any):
        self._model = model or OreusToolModel(**kwargs)

    def complete(self, prompt: str) -> str:
        message = self._model._post(  # noqa: SLF001 - même transport, autre forme de sortie
            {"model": self._model.model, "messages": [{"role": "user", "content": prompt}]}
        )
        return str(message.get("content") or "")


def make_model(**kwargs: Any) -> OreusToolModel | None:
    """Adaptateur Oreus si la configuration existe, sinon ``None`` : l'agent garde son repli."""
    try:
        return OreusToolModel(**kwargs)
    except OreusError:
        return None


def _loads(raw: Any) -> dict[str, Any]:
    """Arguments d'un appel d'outil. Un JSON illisible n'est pas exécuté."""
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise OreusError(f"arguments d'outil illisibles : {raw!r}") from exc
    if not isinstance(parsed, dict):
        raise OreusError(f"arguments d'outil illisibles : {raw!r}")
    return parsed
