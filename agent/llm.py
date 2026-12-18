"""Traduction de consignes par des modèles texte compatibles OpenAI."""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable
from typing import Annotated, Protocol, TypeVar

import requests
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError, model_validator

from agent.models import Instruction, Scene
from agent.oreus import OreusError, chat_completions_url, post_chat_completion

_GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
_GEMINI_MODELE = "gemini-3.5-flash-lite"
# Panne passagère d'Oreus, mesurée le 18 décembre : 11 appels sur 24 en échec,
# par salves de 6 s au plus. On insiste, avec une pause, sans bloquer la démo.
ESSAIS_MAX = 8
PAUSE_PANNE_S = 1.0
DUREE_MAX_PANNE_S = 20.0
_Texte = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
_Contrat = TypeVar("_Contrat", bound=BaseModel)


class TextModel(Protocol):
    def complete(self, messages: list[dict]) -> str: ...


class Comprehension(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instruction: Instruction | None = None
    pourquoi: _Texte | None = None
    question: _Texte | None = None

    @model_validator(mode="after")
    def _objectif_ou_question(self) -> Comprehension:
        if self.question is not None:
            if self.instruction is None and self.pourquoi is None:
                return self
        elif self.instruction is not None and self.pourquoi is not None:
            if self.instruction.clarification_needed is None:
                return self
        raise ValueError("Fournis soit instruction et pourquoi, soit question seule.")


class OpenAICompatibleModel:
    def __init__(
        self, base_url: str, api_key: str, model: str, timeout: float = 30,
        session: requests.Session | None = None,
    ):
        self.base_url = base_url
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.session = session if session is not None else requests.Session()
        self.tokens: dict[str, int] = {}

    def complete(self, messages: list[dict]) -> str:
        self.tokens = {}
        data = post_chat_completion(
            self.session, chat_completions_url(self.base_url), self.api_key,
            {"model": self.model, "messages": messages}, self.timeout,
        )
        usage = data.get("usage")
        if isinstance(usage, dict):
            self.tokens = {
                champ: usage[champ]
                for champ in ("prompt_tokens", "completion_tokens", "total_tokens")
                if type(usage.get(champ)) is int
            }
        contenu = data["choices"][0]["message"].get("content")
        return contenu if isinstance(contenu, str) else ""


def extraire_json(texte: str) -> dict:
    """Lit un objet JSON, même entouré de Markdown ou de texte."""
    bloc = re.search(r"```(?:json)?[ \t]*\r?\n(.*?)```", texte, re.IGNORECASE | re.DOTALL)
    if bloc:
        objet = json.loads(bloc.group(1))
    else:
        debut = texte.find("{")
        if debut == -1:
            raise ValueError("Aucun objet JSON lisible dans la réponse.")
        objet, _ = json.JSONDecoder().raw_decode(texte, debut)
    if not isinstance(objet, dict):
        raise ValueError("La réponse doit contenir un objet JSON.")
    return objet


class FallbackModel:
    """Essaie chaque fournisseur et valide le résultat avant de le retourner."""

    def __init__(
        self, fournisseurs: list[tuple[str, TextModel]],
        journaliser: Callable[[dict, str | None], None] | None = None,
        verifier_arret: Callable[[], None] | None = None,
        journaliser_reponse: Callable[[str, int, str], None] | None = None,
    ):
        self.fournisseurs = fournisseurs
        self.journaliser = journaliser
        self.verifier_arret = verifier_arret
        self.journaliser_reponse = journaliser_reponse

    def complete_json(self, messages: list[dict], contrat: type[_Contrat]) -> tuple[_Contrat, str] | None:
        for fournisseur, modele in self.fournisseurs:
            dialogue = messages.copy()
            corrections = 0
            depart = time.monotonic()
            for essai in range(1, ESSAIS_MAX + 1):
                if self.verifier_arret is not None:
                    self.verifier_arret()
                debut = time.monotonic()
                erreur = None
                resultat = None
                correction = None
                sans_json = False
                try:
                    texte = modele.complete(dialogue)
                except OreusError as exc:
                    erreur = str(exc)
                except (requests.RequestException, OSError) as exc:
                    statut = getattr(getattr(exc, "response", None), "status_code", None)
                    erreur = f"Le service a répondu HTTP {statut}." if statut else (
                        "Délai de réponse dépassé."
                        if isinstance(exc, (requests.Timeout, TimeoutError)) else "Service injoignable."
                    )
                else:
                    if self.journaliser_reponse is not None:
                        self.journaliser_reponse(fournisseur, essai, texte)
                    try:
                        objet = extraire_json(texte)
                    except ValueError as exc:
                        if "{" not in texte:
                            # Pas le moindre JSON : Oreus renvoie parfois HTTP 200 avec
                            # « Model provider request failed ». Panne passagère, pas une
                            # erreur de format : on renvoie la même demande.
                            erreur = f"Réponse sans JSON : {texte.strip()[:120] or 'vide'}"
                            sans_json = True
                        else:
                            erreur = "Réponse JSON invalide."
                            correction = str(exc)
                    else:
                        try:
                            resultat = contrat.model_validate(objet)
                        except ValidationError as exc:
                            erreur = "Réponse JSON invalide."
                            correction = str(exc.errors(include_input=False, include_url=False))
                if self.journaliser is not None:
                    details = {
                        "fournisseur": fournisseur, "essai": essai,
                        "duree_ms": round((time.monotonic() - debut) * 1000),
                    }
                    if tokens := getattr(modele, "tokens", None):
                        details["tokens"] = tokens
                    self.journaliser(details, erreur)
                if resultat is not None:
                    return resultat, fournisseur
                if sans_json:
                    if time.monotonic() - depart + PAUSE_PANNE_S >= DUREE_MAX_PANNE_S:
                        break
                    if essai < ESSAIS_MAX:
                        time.sleep(PAUSE_PANNE_S)
                    continue  # même dialogue, nouvel essai
                # Panne du service, ou JSON déjà corrigé une fois : fournisseur suivant.
                if correction is None or corrections >= 1:
                    break
                corrections += 1
                dialogue = [
                    *messages, {"role": "assistant", "content": texte},
                    {"role": "user", "content": f"Corrige ce JSON et renvoie uniquement l'objet corrigé. Erreur : {correction}"},
                ]
        return None


def modeles_configures() -> list[tuple[str, TextModel]]:
    modeles = []
    defauts = {"oreus": ("https://app.oreus.ai", ""), "gemini": (_GEMINI_URL, _GEMINI_MODELE)}
    noms = os.environ.get("LLM_PROVIDERS", "oreus,gemini").lower().split(",")
    for nom in dict.fromkeys(nom.strip() for nom in noms if nom.strip()):
        prefixe = nom.upper()
        cle = os.environ.get(f"{prefixe}_API_KEY", "").strip()
        if not cle:
            continue
        url_defaut, modele_defaut = defauts.get(nom, ("", ""))
        url = os.environ.get(f"{prefixe}_BASE_URL", "").strip() or url_defaut
        modele = os.environ.get(f"{prefixe}_MODEL", "").strip() or modele_defaut
        if url and modele:
            timeout = float(os.environ.get(f"{prefixe}_HTTP_TIMEOUT", "30"))
            modeles.append((nom, OpenAICompatibleModel(url, cle, modele, timeout)))
    return modeles


def comprendre(
    phrase: str, scene: Scene, modeles: FallbackModel, contexte: list[dict] | None = None,
) -> tuple[Comprehension, str] | None:
    schema = json.dumps(Comprehension.model_json_schema(), ensure_ascii=False)
    # Les positions et identifiants sont réservés au planificateur et au vérificateur.
    perception = {
        "objets": [objet.model_dump(include={"type", "color", "size"}) for objet in scene.objects],
        "plateaux": [plateau.color for plateau in scene.platforms],
    }
    messages = [
        {"role": "system", "content": (
            "Traduis la consigne en un objectif pour un bras simulé. Réponds uniquement en JSON "
            "selon ce schéma : " + schema + "\n"
            "Renvoie instruction et pourquoi (une phrase en français), ou question seule si l'objectif "
            "ne peut pas être exprimé sans une précision. Décris les relations spatiales avec spatial. "
            "Si le sélecteur est clair mais peut désigner plusieurs objets, conserve-le : le planificateur "
            "contrôlera l'ambiguïté. N'invente ni règle ni coordonnées.\n"
            "Objets et plateaux observés : " + json.dumps(perception, ensure_ascii=False)
        )},
        *(contexte or []),
        {"role": "user", "content": phrase},
    ]
    return modeles.complete_json(messages, Comprehension)
