# Équipe 05 — Hackathon IA Code4Sud × Oreus

Projet de l'équipe 05, réalisé pendant le hackathon (L'Épopée, Marseille, 16-18 décembre 2026). Organisé par Code4Sud avec Oreus, HPE, AMD et iQANTO, avec le soutien de Bpifrance.

## Le projet

_Deux ou trois phrases : le problème, la solution, pour qui._

## Formats d'échange entre modules

Définis dans `agent/models.py` (Pydantic). Positions en mètres, repère `base_link`.

| Format | Produit par | Contenu |
|---|---|---|
| `Scene` | vision | Objets (`cube` ou `ball`, couleur, taille, pixel, position) et plateaux |
| `Instruction` | parseur de consignes (LLM) | Objectif seul : `move_object`, `pick_object` ou `sort_objects` avec règles et exceptions. Aucune coordonnée. `clarification_needed` bloque toute action |
| `Plan` | planificateur | Une action par objet : étapes du pick and place et points de passage |
| `MissionResult` | vérificateur | `success`, `failure` ou `clarification_needed`, tentatives, dernière erreur, explication |

Un champ inconnu est refusé : un JSON du LLM qui invente des coordonnées échoue à la validation.

## Compréhension des consignes

`agent/nlp_parser.py` transforme une phrase en `Instruction`.

- Sans modèle, `parse_instruction` comprend les consignes S1 à S7 en local.
- Avec un objet qui a `complete(prompt) -> str`, la réponse doit être ce JSON. Un JSON invalide est redemandé une fois, puis rejeté.
- `detect_ambiguity` compare l'objectif à la scène : objet absent, plateau absent, ou plusieurs cubes possibles. Dans ce dernier cas, rien ne doit bouger.
- `agent/memory.py` garde la question. « le grand » ou « sur le plateau bleu » complète l'objectif en attente.

## Lancer le projet

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pytest
```

## Publier sur le site du hackathon

1. Complétez `projet.json` (nom, pitch, description, écoles, technologies, liens).
2. Ajoutez vos captures dans `captures/` et listez-les dans `projet.json`.
3. Déposez votre vidéo de démo à la racine du dépôt, sous le nom `video.mp4`, et écrivez `"video": "video.mp4"` dans `projet.json` : elle se lit sur votre fiche. Un enregistrement d'écran de 1 à 3 minutes, en MP4 (H.264), 1080p, de moins de 50 Mo ; GitHub refuse un fichier de plus de 100 Mo.
4. Poussez sur `main` : votre fiche est mise à jour en une à deux minutes. Elle reste cachée au public jusqu'à la révélation des projets (vendredi 18 décembre à 11h30) ; d'ici là, vérifiez-la avec le lien d'aperçu épinglé dans le salon Discord de votre équipe.

Toute la doc : https://belugo.code4sud.fr/doc/

## Démo en ligne

Si votre projet est un site sans serveur, il est publié automatiquement sur GitHub Pages à chaque push :
`https://code4sud.github.io/2026-12-equipe-05/`. Reportez cette adresse dans le champ `demo` de `projet.json`.

## Licence

MIT — voir `LICENSE`.
