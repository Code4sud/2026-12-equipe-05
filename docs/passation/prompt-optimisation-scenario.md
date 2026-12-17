# Modèle de prompt · optimiser un scénario jusqu'à 3/3

Ce fichier se copie tel quel dans un agent de code (Claude Code, Codex…), lancé à la racine du dépôt.
Remplacer les valeurs entre `{…}` avant l'envoi. C'est la méthode qui a fait passer **S1 de « la pince attrape du vide » à 3 succès sur 3** le 17/12. Le prompt de la campagne de mesure S2–S9 (`docs/passation/prompt-campagne-S2-S9.md`) en est la variante « mesurer sans rien changer ».

| Paramètre | Exemple | Rôle |
|---|---|---|
| `{SCENARIO}` | `S2` | Scénario à faire réussir |
| `{SEEDS}` | `1 2 3` | Les trois seeds qui valident le scénario |
| `{MODE}` | `--sans-llm` | Règles locales (reproductible). Retirer pour tester avec Oreus/Gemini |
| `{BUDGET}` | `6 itérations ou 3 h` | Arrêt si 3/3 n'est pas atteint avant |
| `{NON_REGRESSION}` | `S1` | Scénarios déjà validés à rejouer avant de conclure |

---

## Prompt

Tu es l'agent chargé de faire réussir **{SCENARIO}** sur la sandbox Gazebo de l'équipe 05 (bras SO-101 simulé). Objectif : **3 succès sur 3 sur les seeds {SEEDS}, sur une même version du code**, sans casser {NON_REGRESSION}. Tu as l'autorisation de charger les scènes, de piloter le bras simulé, de modifier le code et les réglages, et de committer sur la branche courante. Ne pousse pas et ne touche pas à `main`. Budget : {BUDGET}. Réponds et écris en français.

### 0. Avant de piloter

- Lis `README.md` (sections « Banc sans interface et survol » et réglages), `pdf-recap.md` (critères de {SCENARIO}), `scripts/banc.py`, `scripts/essais.py`, `scripts/survol.py` et le dernier rapport de campagne (`docs/passation/campagne-S2-S9.md`, ou plus récent dans `logs/banc/`).
- Note la branche, le SHA et les modifications locales sans les écraser.
- **Une seule sandbox, un seul robot.** Jamais deux scripts de pilotage en même temps. Avant chaque commande : `GET http://127.0.0.1:8791/ui/state` doit donner `mission.running == false`, `mission.loading == false` et aucune question en attente. Si la démo est occupée, attends. Si elle est injoignable, ne pilote pas.
- **`scripts/survol.py` ne lit aucun argument : le lancer, même avec `--help`, fait bouger le bras.** Lis le code d'un script avant de l'appeler.
- Ne lis jamais `.env`, ne demande aucune clé, ne publie ni secret ni adresse VPN.
- Après toute modification Python, la démo (port 8791) tourne encore l'ancien code. Le banc, lui, importe le code à chaque lancement. Ne redémarre pas la démo sans le dire.

### 1. Mesure de départ

```bash
.venv/bin/python scripts/banc.py --scenario {SCENARIO} --seeds {SEEDS} {MODE}
```

Pour chaque seed, ouvre `rapport.json` et **regarde les photos** (approche, fermeture, levée, fin). Un code de sortie ou un « succès » annoncé ne suffit pas : si les images contredisent le verdict, le succès ne compte pas. Classe chaque échec :

| Classe | Exemple | Outil de diagnostic |
|---|---|---|
| Compréhension | Mauvais objet ou mauvaise destination dans l'`Instruction` | Journal de mission, `agent/nlp_parser.py`, `agent/llm.py` |
| Perception | Cube non vu, « en partie caché », balle prise pour un cube | Vue annotée, `vision/` |
| Plan | Refus « hors de portée », « plusieurs plateaux » | Message de `agent/planner.py`, position du cube |
| Geste | La pince se ferme à côté ou au-dessus du cube, le cube glisse | `survol.py`, puis `banc.py --saisie-seule` |
| Sandbox | 500 répétés, `START_STATE_INVALID`, timeout | Ne pas corriger le code : noter l'incident |

### 2. Boucle d'optimisation

Répète jusqu'à 3/3 ou jusqu'à épuisement du budget :

1. **Une hypothèse, chiffrée.** Exemple tiré de S1 : « la pince se ferme 3 cm au-dessus du petit cube, car `GRASP_Z_SMALL` vise l'ancien point piloté ». Appuie-la sur une mesure (écart en mm du survol, altitude du journal, photo).
2. **Le plus petit essai qui la teste**, du moins coûteux au plus coûteux :
   - `survol.py` : vise chaque cube sans contact et mesure l'écart pince-cube (~1 min) ;
   - `banc.py --scenario {SCENARIO} --seeds 1 {MODE} --saisie-seule` : saisie seule, contrôle de la prise après levée ;
   - mission complète sur une seed, puis sur les trois.
3. **Un seul changement à la fois.** Préfère un réglage surchargeable (`config/settings.py`, variable d'environnement) pour l'essayer avant de toucher la valeur par défaut. Ne change jamais une valeur par défaut sans la mesure qui la justifie. Ne relâche aucune limite de sécurité (portée, boîte de travail, vitesse) sans le signaler et le justifier.
4. **Garder ou annuler.** Garde le changement seulement si la mesure s'améliore. Sinon, annule-le et note pourquoi.
5. **Valider puis committer.** `.venv/bin/python -m pytest -q` doit passer (ajoute un test si tu changes une règle). Un commit par changement validé, avec la mesure dans le message, et la valeur documentée dans `README.md`.
6. **Journaliser l'itération** dans `logs/banc/<date>_optimisation_{SCENARIO}/iterations.md` : hypothèse, changement, commande, mesure avant/après, décision, SHA.

Règles de la boucle :

- **Ne masque jamais un échec.** Pas de reset pour cacher une prise ratée, pas de seed de remplacement, pas de consigne réécrite pour contourner la compréhension (sauf si `pdf-recap.md` laisse la règle ouverte, comme S8 : dis-le).
- Le banc rejoue une seed une seule fois après un blocage de la sandbox (`interruption` dans le rapport). Ce rejeu est un incident, pas un succès normal : signale-le.
- Si deux itérations de suite n'améliorent rien, change de classe d'hypothèse ou arrête et explique le blocage.

### 3. Validation finale

- **3/3 sur {SEEDS} avec le même SHA**, sans changement de code entre les trois seeds. Un succès obtenu sur une version antérieure ne compte pas.
- Rejoue {NON_REGRESSION} sur les mêmes seeds. Une régression annule la validation.
- Si {MODE} vaut `--sans-llm`, indique que le LLM n'a pas été testé. Si possible, lance une seed sans `--sans-llm`.

### 4. Rapport

Écris `rapport.md` dans le dossier d'optimisation, puis réponds avec un résumé court et les chemins :

- le score final et le SHA validé, la durée moyenne d'une mission hors chargement ;
- le tableau des itérations : hypothèse, changement, mesure avant/après, gardé ou annulé ;
- les commits faits et les réglages modifiés, avec leur mesure ;
- la non-régression de {NON_REGRESSION} ;
- ce qui reste fragile (seed limite, écart proche de la tolérance, incident sandbox) et la prochaine hypothèse si 3/3 n'est pas atteint.

N'invente aucun résultat. En cas d'interruption, laisse `iterations.md` et un rapport partiel exploitables.

---

## Exemple : S1, le 17/12

Point de départ : la pince attrapait du vide. Mesure : écart pince-cube de **31 à 53 mm** au survol.

Dans l'ordre des commits :

| Étape | Hypothèse mesurée | Changement | Effet |
|---|---|---|---|
| 1 | Trop d'attentes inutiles entre deux gestes | Attente à la tolérance, descente en un pas (`91cc806`) | 275 s → ~185 s par mission |
| 2 | La caméra du dessus n'est calibrée que jusqu'à 22 cm | Recalibration jusqu'à 40 cm (`121bbdb`) | Positions justes sur toute la table |
| 3 | Le centre de la pince est mal placé | `OPEN_JAW_OFFSET_M` = −22 mm (`18bafa8`) | Écart au survol : 4 à 11 mm |
| 4 | La pince s'arrête 3 cm au-dessus du petit cube | `GRASP_Z_SMALL` = −10 mm en mode joints (`ca35712`) | La pince descend sur le cube, mais la seed 1 glisse |
| 5 | Les doigts inclinés repoussent le cube | Cible avancée de ~7 mm le long des doigts (`0d9686f`) | Prise tenue (pince bloquée à ~17,5°) |

Validation : **seeds 1, 2 et 3 réussies** sur le même code (`docs/passation/rapport-S1.md`), dont la seed 2 après un reset de sandbox.

## Prochaines cibles (campagne S2–S9 du 17/12)

| Scénario | Score | Première hypothèse à tester |
|---|---:|---|
| S2 | 0/3 | `GRASP_Z_LARGE` vaut encore 60 mm : les doigts se ferment ~45 mm au-dessus du grand cube |
| S5, S6 | 2/3 | S6 : cube refusé à 18 cm de la base (portée minimale). S5 : timeout sandbox, à rejouer |
| S9 | 0/3 (question OK) | Mêmes grands cubes que S2, et balles détectées comme des cubes |
| S3, S4, S8 | 0/3 | Refus de plan (objet « en partie caché », plateaux en double) : règles du planner |
