import json

import pytest
import requests

from agent import llm
from agent.llm import Comprehension, FallbackModel, OpenAICompatibleModel, modeles_configures

QUESTION = '{"question": "Sur quel plateau ?"}'
MESSAGES = [{"role": "user", "content": "Dépose le cube bleu."}]


@pytest.fixture(autouse=True)
def sans_pause(monkeypatch):
    monkeypatch.setattr(llm, "PAUSE_PANNE_S", 0.0)


class Modele:
    def __init__(self, *reponses):
        self.reponses = iter(reponses)
        self.appels = []

    def complete(self, messages):
        self.appels.append(messages)
        reponse = next(self.reponses)
        if isinstance(reponse, Exception):
            raise reponse
        return reponse


@pytest.mark.parametrize("texte", [QUESTION, f"Voici le JSON.\n{QUESTION}\nMerci.", f"```json\n{QUESTION}\n```"])
def test_json_avec_ou_sans_enrobage(texte):
    modele = Modele(texte)
    resultat, fournisseur = FallbackModel([("oreus", modele)]).complete_json(MESSAGES, Comprehension)
    assert resultat.question == json.loads(QUESTION)["question"]
    assert fournisseur == "oreus"
    assert modele.appels == [MESSAGES]


def test_objet_imbrique_dans_un_json_malforme_est_refuse():
    modele = Modele('{"contenu": ' + QUESTION, QUESTION)
    FallbackModel([("oreus", modele)]).complete_json(MESSAGES, Comprehension)
    assert len(modele.appels) == 2


def test_relance_avec_erreur_de_validation():
    modele = Modele('{"question": "", "plan_id": "inventé"}', QUESTION)
    appels = []
    chaine = FallbackModel([("oreus", modele)], lambda details, erreur: appels.append((details, erreur)))
    resultat, _ = chaine.complete_json(MESSAGES, Comprehension)
    assert resultat.question
    assert "plan_id" in modele.appels[1][-1]["content"]
    assert [details["essai"] for details, _ in appels] == [1, 2]
    assert [erreur for _, erreur in appels] == ["Réponse JSON invalide.", None]


@pytest.mark.parametrize("panne", [requests.ConnectionError(), requests.Timeout(), 500, 401])
def test_erreur_transport_bascule_sur_le_suivant(panne):
    class Session:
        def post(self, url, json, headers, timeout):
            if isinstance(panne, Exception):
                raise panne
            return type("Reponse", (), {"status_code": panne})()

    oreus = OpenAICompatibleModel("https://oreus.invalid", "test", "modele", session=Session())
    gemini = Modele(QUESTION)
    appels = []
    chaine = FallbackModel([("oreus", oreus), ("gemini", gemini)], lambda *ligne: appels.append(ligne))
    _, fournisseur = chaine.complete_json(MESSAGES, Comprehension)
    assert fournisseur == "gemini"
    assert [details["fournisseur"] for details, _ in appels] == ["oreus", "gemini"]
    assert appels[0][1]
    if isinstance(panne, int):
        assert f"HTTP {panne}" in appels[0][1]


def test_adaptateur_envoie_uniquement_le_texte_et_journalise_les_tokens():
    class Reponse:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": QUESTION}}], "usage": {"total_tokens": 40}}

    class Session:
        def post(self, url, json, headers, timeout):
            assert url == "https://exemple.invalid/v1/chat/completions"
            assert json == {"messages": MESSAGES, "model": "modele"}
            assert timeout == 5
            return Reponse()

    modele = OpenAICompatibleModel("https://exemple.invalid/v1", "test", "modele", 5, Session())
    appels = []
    FallbackModel([("exemple", modele)], lambda *ligne: appels.append(ligne)).complete_json(MESSAGES, Comprehension)
    assert appels[0][0]["tokens"] == {"total_tokens": 40}


def test_configuration_ordre_et_cle_absente(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDERS", " Gemini , absent , Oreus ")
    monkeypatch.delenv("ABSENT_API_KEY", raising=False)
    monkeypatch.setenv("ABSENT_BASE_URL", "https://absent.invalid/v1")
    monkeypatch.setenv("ABSENT_MODEL", "modele")
    monkeypatch.setenv("OREUS_API_KEY", "test")
    monkeypatch.setenv("OREUS_MODEL", "modele")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_BASE_URL", raising=False)
    (premier, gemini), (second, _) = modeles_configures()
    assert (premier, second) == ("gemini", "oreus")
    assert gemini.base_url == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert gemini.model == "gemini-3.5-flash-lite"
    monkeypatch.setenv("LLM_PROVIDERS", "")
    assert modeles_configures() == []


def test_reponse_sans_json_renvoie_la_meme_demande():
    # Oreus répond parfois HTTP 200 « Model provider request failed » : panne passagère.
    modele = Modele("Model provider request failed", QUESTION)
    appels = []
    chaine = FallbackModel([("oreus", modele)], lambda details, erreur: appels.append(erreur))
    resultat, fournisseur = chaine.complete_json(MESSAGES, Comprehension)
    assert fournisseur == "oreus" and resultat.question
    assert modele.appels == [MESSAGES, MESSAGES]  # aucune demande de correction
    assert appels[0].startswith("Réponse sans JSON")


def test_panne_passagere_puis_correction():
    modele = Modele("Model provider request failed", '{"question": ""}', QUESTION)
    resultat, _ = FallbackModel([("oreus", modele)]).complete_json(MESSAGES, Comprehension)
    assert resultat.question
    assert len(modele.appels) == 3
    assert "Corrige ce JSON" in modele.appels[2][-1]["content"]


def test_une_seule_correction_puis_fournisseur_suivant():
    oreus = Modele('{"question": ""}', '{"question": ""}')
    gemini = Modele(QUESTION)
    _, fournisseur = FallbackModel([("oreus", oreus), ("gemini", gemini)]).complete_json(MESSAGES, Comprehension)
    assert fournisseur == "gemini"
    assert len(oreus.appels) == 2


def test_panne_qui_dure_passe_au_suivant():
    oreus = Modele(*["échec"] * llm.ESSAIS_MAX)
    gemini = Modele(QUESTION)
    _, fournisseur = FallbackModel([("oreus", oreus), ("gemini", gemini)]).complete_json(MESSAGES, Comprehension)
    assert fournisseur == "gemini"
    assert len(oreus.appels) == llm.ESSAIS_MAX


def test_salve_de_pannes_oreus_est_absorbee():
    # 18 décembre, S1 depuis la page : trois échecs en 1,3 s, puis règles locales.
    oreus = Modele(*["Model provider request failed"] * 5, QUESTION)
    _, fournisseur = FallbackModel([("oreus", oreus)]).complete_json(MESSAGES, Comprehension)
    assert fournisseur == "oreus"


def test_panne_trop_longue_ne_bloque_pas_la_demo(monkeypatch):
    monkeypatch.setattr(llm, "DUREE_MAX_PANNE_S", 0.0)
    oreus = Modele("échec")
    assert FallbackModel([("oreus", oreus)]).complete_json(MESSAGES, Comprehension) is None
