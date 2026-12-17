"""Teste la traduction des neuf consignes sur les fournisseurs de l'environnement.

Usage : python scripts/llm_smoke.py
Les scènes viennent des images de test. S8 utilise la scène de tri de S4,
faute d'image S8 dans les fixtures.
"""

import re
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from agent.llm import FallbackModel, comprendre, modeles_configures
from vision.vision import decode_depth, decode_rgb, observe


def main() -> int:
    fournisseurs = modeles_configures()
    if not fournisseurs:
        print("Aucun fournisseur configuré dans l'environnement.")
        return 2

    recap = (RACINE / "pdf-recap.md").read_text(encoding="utf-8")
    consignes = re.findall(r"^\| (S[1-9]) \| \d+ \| ([^|]+?) \|", recap, re.MULTILINE)
    dossiers = RACINE / "tests" / "fixtures" / "scenes"
    scenes = {}
    for scenario, _ in consignes:
        image = "S4" if scenario == "S8" else scenario
        rgb = decode_rgb((dossiers / f"{image}_rgb.png").read_bytes())
        profondeur = decode_depth((dossiers / f"{image}_depth.png").read_bytes())
        scenes[scenario], _, _ = observe(rgb, profondeur)

    tout_valide = True
    for nom, modele in fournisseurs:
        chaine = FallbackModel([(nom, modele)])
        valides = 0
        for scenario, phrase in consignes:
            valide = comprendre(phrase, scenes[scenario], chaine) is not None
            valides += valide
            print(f"{nom} · {scenario} · {'JSON valide' if valide else 'échec'}")
        print(f"{nom} · {valides}/{len(consignes)} JSON valides")
        tout_valide &= valides == len(consignes)
    return 0 if tout_valide else 1


if __name__ == "__main__":
    sys.exit(main())
