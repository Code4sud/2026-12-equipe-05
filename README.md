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

## Planificateur

`agent/planner.py` transforme une `Instruction` et une `Scene` en `Plan`, sans LLM.

- `select_object` filtre par type, couleur et taille, puis applique la relation spatiale : le plus proche, le plus à gauche ou à droite, le dernier, ou le n-ième à gauche ou à droite d'un objet.
- `select_platform` choisit le plateau par couleur, par la couleur de l'objet, ou par côté.
- Pour un rangement, les exceptions sont traitées d'abord et retirées de la règle générale. Un cube déjà sur le bon plateau est sauté.
- Plusieurs cubes sur un même plateau sont posés à des emplacements distincts, espacés de `DROP_SPACING` et libres de tout cube déjà présent.
- Un objet ou un plateau sans position bloque le plan : sans calibration, gauche et droite n'ont pas de sens.
- `validate_plan` refuse un objet absent, un objet déplacé deux fois ou un point de passage hors du volume de travail.
- `to_controller_steps` produit les étapes `pick` et `place` de `robot_controller.execute_plan`. Le contrôleur repasse exactement par les points du plan, car il lit les mêmes altitudes dans la configuration ; un test le vérifie.

Gauche et droite suivent le repère ROS : +y est à gauche du robot. Si la caméra ou le jury lisent la scène dans l'autre sens, `LEFT_IS_POSITIVE_Y=0` inverse ce sens.

## Agent : qui décide quoi

`agent/agent.py` tient une règle unique : **Oreus orchestre, le Python valide et commande.** Le modèle choisit parmi six outils (`observe_scene`, `detect_objects`, `move_robot`, `control_gripper`, `verify_result`, `ask_clarification`) et rien d'autre. Il ne reçoit jamais l'URL de la sandbox, ne compose aucune requête HTTP et ne fournit aucune coordonnée : seul le Python appelle `SandboxClient`. `move_robot` n'accepte qu'un plan déjà passé par `validate_plan` puis converti par `to_controller_steps` ; `control_gripper` n'accepte qu'un état `open` ou `closed`, jamais un angle. Un outil inconnu ou un argument interdit est refusé et journalisé, sans atteindre la sandbox.

L'ordre d'une mission est fixé par le code, pas par le modèle : consigne, observation, `parse_instruction`, `detect_ambiguity`. Si la cible est ambiguë, `ask_clarification` s'arrête là et **aucun mouvement n'est commandé**. Sinon `build_plan`, `execute_plan`, puis `verify_result`. En cas d'échec, replan sur une nouvelle observation dans la limite de `MAX_ATTEMPTS`, puis un `MissionResult` en échec explicite. Une erreur du contrôleur déclenche `emergency_stop`, puis remonte dans le journal et dans `MissionResult.last_error`.

Chaque appel d'outil est journalisé (nom, arguments, résultat ou erreur, horodatage) dans `Agent.journal` / `journal_dicts()`, prêt pour l'interface de démo (#15). Aucun second LLM ne résume la mission.

### Brancher Oreus

L'adaptateur suit la référence [docs.oreus.ai](https://docs.oreus.ai/en/docs/api) : `POST /api/v1/external/inference/chat/completions`, avec une **clé de modèle**. Une clé d'agent ignore `tools` et ne peut pas appeler `move_robot`. `OREUS_MODEL` est l'identifiant renvoyé par `GET /api/v1/external/inference/models`.

```bash
export OREUS_BASE_URL="https://app.oreus.ai"
export OREUS_API_KEY="…"          # clé de modèle, jamais dans le dépôt
export OREUS_MODEL="…"            # id listé par l'API
```

Sans ces réglages, `make_model()` renvoie `None` et l'agent retombe sur `parse_instruction` sans réseau. `verify_result` relit la scène après le mouvement. Un JSON d'arguments illisible n'exécute rien.

### En attente des modules voisins

La vision (#4) et le vérificateur (#10) ne sont pas encore sur `main`. `agent/perception.py` pose leurs protocoles injectables, `SceneObserver.observe()` et `ResultVerifier.verify()`, sans les implémenter : l'agent reçoit l'objet par argument. `StaticSceneObserver` et `AlwaysSuccessVerifier` servent aux tests et à la démo sans bras.
## Vision et calibration

`vision/vision.py` lit l'image du dessus (RGB 1280×720 + profondeur 16 bits en mm, alignée pixel à pixel) et produit une `Scene`. `vision/calibration.py` convertit un pixel en mètres dans `base_link`.

```python
scene, objets, plateaux = observe(decode_rgb(png_rgb), decode_depth(png_depth), load_calibration())
```

Seuils mesurés sur les images de `tests/fixtures/scenes` (S1 à S9, deux seeds), pas devinés :

| Mesure | Valeur |
|---|---|
| Objets (cubes, balles) | S ≈ 250 ; teinte rouge 0, jaune 30, bleu 120 |
| Plateaux « light » | S 60 à 86 ; teinte rouge 0, jaune 26, bleu 102 |
| Face supérieure, petit cube | 529 à 623 px (2,5 cm, dessus à 984 mm) |
| Face supérieure, grand cube | 1089 à 1254 px (3,5 cm, dessus à 974 mm) |
| Seuil de taille | 820 px |
| Cube / balle | circularité 0,79 (carré) / 0,87 à 0,90 (disque), seuil 0,84 |

Les identifiants (`cube_blue_1`, `platform_red_1`…) sont numérotés de gauche à droite dans l'image. Un objet dont le centre tombe dans un plateau porte `on_tray` dans sa détection. `object_in_gripper()` confirme la prise avec la caméra pince. Il n'a pas encore été vérifié sur une vraie saisie.

Chaîne de calibration : `pixel (u, v) → profondeur → point caméra → base_link`.

- La caméra est à la verticale : la table donne 1009 mm sur toute l'image. Elle est à z = 0,989 m (1,009 − 0,02).
- Focale f = 945 px, mesurée sur ~80 cubes (côté en pixels × profondeur / hauteur).
- Axes : vers le haut de l'image = +x, vers la gauche = +y. Rotation résiduelle −2,5°, axe optique en (0,278 ; −0,004).
- 7 poses du bras, non alignées (x = 0,16 et 0,22 m ; y de −0,12 à +0,12 m) : **erreur max 0,85 cm**. Points tenus à l'écart du réglage : la calibration du matin (3 points) prédit ceux de l'après-midi à **1,2 à 1,9 cm**. Contrôle indépendant : `base_link` se projette en (648, 625), à ~1 cm de l'axe du moteur de base vu dans l'image.
- Limite : le bout des mâchoires n'est qu'un repère du point piloté. À pose égale, il bouge de ~17 px selon l'inclinaison de la pince. Les poses où la pince pointe vers le bas sont exclues (pointe invisible).
- Protocole reproductible : `python scripts/calibrate.py capture <dossier>`, noter le pixel du bout des mâchoires, puis `python scripts/calibrate.py fit <dossier>/points.json --write`.

À savoir pour le pick and place :

- Le point piloté par `/move/pose/manipulator` et renvoyé par `/state/robot` est environ **11 cm en arrière du bout des mâchoires** (ajusté : 10,8 cm).
- `/kinematics/forward` ne donne pas la même pose que `/state/robot` pour les mêmes angles : 9,4 cm d'écart en x au repos.
- `/state/robot` tombe régulièrement en erreur 500 ; recharger un scénario le relance pour un temps. Pas encore de point à x = 0,28 m pour cette raison.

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
