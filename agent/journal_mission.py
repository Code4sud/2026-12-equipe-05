"""Persistance JSONL du serveur de démo."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from agent.agent import ToolLog
from agent.models import MissionResult

_LOG = logging.getLogger(__name__)
_RACINE = Path(__file__).resolve().parents[1]


def _date() -> datetime:
    return datetime.now().astimezone()


class JournauxMissions:
    def __init__(self) -> None:
        dossier = os.environ.get("LOG_DIR", "logs")
        self.dossier = _RACINE / dossier if dossier else None
        self.images = os.environ.get("LOG_IMAGES") == "1"
        self._verrou = threading.Lock()
        self._erreur_signalee = False

    def _signaler(self, erreur: Exception) -> None:
        if not self._erreur_signalee:
            _LOG.warning("Journal des missions indisponible : %s", erreur)
            self._erreur_signalee = True

    def ecrire(self, chemin: Path, ligne: dict[str, Any]) -> None:
        with self._verrou:
            try:
                contenu = json.dumps(ligne, ensure_ascii=False, allow_nan=False, default=str)
                chemin.parent.mkdir(parents=True, exist_ok=True)
                with chemin.open("a", encoding="utf-8") as fichier:
                    fichier.write(contenu + "\n")
            except (OSError, ValueError, TypeError) as exc:
                self._signaler(exc)

    def ecrire_image(self, chemin: Path, png: bytes) -> None:
        with self._verrou:
            try:
                chemin.parent.mkdir(parents=True, exist_ok=True)
                chemin.write_bytes(png)
            except OSError as exc:
                self._signaler(exc)

    def evenement(self, type_: str, mission: JournalMission | None, **details: Any) -> None:
        if self.dossier is not None:
            ligne = {
                "type": type_, "date": _date().isoformat(),
                "mission_id": mission.identifiant if mission else None, **details,
            }
            self.ecrire(self.dossier / "evenements.jsonl", ligne)
            if mission is not None:
                self.ecrire(mission.chemin, ligne)

    def lire(self, identifiant: str) -> tuple[str, bytes] | None:
        if self.dossier is None or re.fullmatch(r"[a-f0-9]{32}", identifiant) is None:
            return None
        with self._verrou:
            try:
                chemin = next((self.dossier / "missions").glob(f"*_{identifiant}.jsonl"), None)
                if chemin is not None:
                    return chemin.name, chemin.read_bytes()
            except FileNotFoundError:
                pass
            except OSError as exc:
                self._signaler(exc)
        return None


class JournalMission:
    def __init__(
        self, journaux: JournauxMissions, dossier: Path, identifiant: str, scenario: str | None,
        seed: int | None, consigne: str, reponse: str | None,
    ) -> None:
        self.journaux = journaux
        self.identifiant = identifiant
        debut = _date()
        self.debut = time.monotonic()
        nom = f"{debut:%Y-%m-%d_%H%M%S}_{scenario or 'libre'}_seed{seed if seed is not None else 'NA'}"
        self.chemin = dossier / "missions" / f"{nom}_{identifiant}.jsonl"
        self.synthese = dossier / "missions.jsonl"
        self.entete = {
            "date": debut.isoformat(), "scenario": scenario, "seed": seed,
            "consigne": consigne, "reponse": reponse,
            "mission_id": identifiant,
        }
        self.tokens = 0
        self.etapes = 0
        self.echecs = 0

    def ligne(self, type_: str, **details: Any) -> None:
        self.journaux.ecrire(self.chemin, {"type": type_, **details})

    def outil(self, entree: ToolLog) -> None:
        self.journaux.ecrire(self.chemin, entree.to_dict())
        if entree.name == "appel_llm":
            usage = entree.arguments.get("tokens") or {}
            total = usage.get("total_tokens")
            if total is None:
                total = sum(usage.get(champ, 0) for champ in ("prompt_tokens", "completion_tokens"))
            self.tokens += total
        elif entree.name == "robot_step":
            # Chaque commande a une ligne de départ et une ligne de résultat.
            self.etapes += "start" not in entree.arguments
            self.echecs += entree.error is not None

    def image(self, moment: str, png: bytes) -> None:
        chemin = self.chemin.with_name(f"{self.chemin.stem}_{moment}.png")
        self.journaux.ecrire_image(chemin, png)

    def terminer(self, resultat: MissionResult, fournisseur: str | None) -> None:
        self.ligne("resultat", resultat=resultat.model_dump(mode="json"))
        self.journaux.ecrire(self.synthese, {
            **self.entete, "duree_s": round(time.monotonic() - self.debut, 3),
            "fournisseur": fournisseur, "statut": resultat.status, "tentatives": resultat.attempts,
            "derniere_erreur": resultat.last_error, "tokens_totaux": self.tokens,
            "etapes_robot": self.etapes, "echecs_robot": self.echecs,
            "fichier": str(self.chemin.relative_to(self.synthese.parent)),
        })
