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
- Le plan vise le bout des mâchoires. En mode `joints`, `to_controller_steps` transmet directement ces coordonnées et `validate_plan` vérifie les trajets verticaux de saisie et de dépôt. En mode `pose`, le planificateur recule chaque cible de `TIP_OFFSET_M` (10,75 cm par défaut) vers la base et vérifie le volume du point piloté.
- Un objet ou un plateau `partial` (en partie caché) n'est jamais visé : son centre est faux. Le plan est refusé jusqu'à une nouvelle observation.
- Un cube est « posé sur un plateau » si la vision a rempli `on_tray`. Sinon, la distance au centre décide (`TRAY_HALF_SIZE`, 5,3 cm).

Gauche et droite suivent le repère ROS : +y est à gauche du robot. Si la caméra ou le jury lisent la scène dans l'autre sens, `LEFT_IS_POSITIVE_Y=0` inverse ce sens.

## Agent de démo

Le serveur observe la scène, puis demande au modèle de traduire la consigne en
un JSON `Comprehension`. Le schéma Pydantic impose un objectif `Instruction`
accompagné d'une justification, ou une question de clarification.
La scène et la mémoire servent à contrôler l'ambiguïté et à interpréter les
réponses courtes. Le Python choisit le plan, commande le robot, vérifie le
résultat et replanifie en cas d'échec. Le chat affiche l'objectif validé, sa
justification et l'origine de la traduction.

Chaque appel au modèle indique dans le journal le fournisseur, la durée, le
verdict de validation et le nombre de jetons si le service le fournit. Un
JSON invalide est redemandé une fois avec l'erreur de validation. En cas
d'échec ou de panne, l'agent essaie le fournisseur suivant, puis les règles
locales. Les anciens appels d'outils restent disponibles pour le serveur MCP.

### Journaux des missions

Le backend écrit un fichier UTF-8 par mission dans
`logs/missions/AAAA-MM-JJ_HHMMSS_<scénario ou libre>_seed<seed>_<id>.jsonl`.
La seed vaut `NA` sans scénario chargé. Chaque ligne est un objet JSON.
Les entrées `ToolLog` gardent leur format d'origine. Les autres lignes ont
un champ `type` et décrivent le début, les messages, la compréhension, les
plans exécutés, l'état du bras aux deux extrémités et le résultat. Le lien
« Journal (.jsonl) » permet de télécharger le fichier depuis le panneau Journal.

`logs/missions.jsonl` contient une synthèse par mission terminée, avec le
temps en secondes, le statut, les jetons annoncés par les fournisseurs et
les compteurs de commandes du bras. Les demandes d'arrêt et de chargement
sont aussi enregistrées dans `logs/evenements.jsonl`. Une demande reçue
pendant une mission figure également dans son fichier détaillé.

`LOG_DIR` règle le dossier, avec les chemins relatifs résolus depuis la
racine du dépôt. `LOG_DIR=` désactive la journalisation. `LOG_IMAGES=1`
ajoute les PNG de la caméra du dessus avant et après la mission.

Pour lire le statut et les jetons de chaque mission :

```bash
jq -r '[.scenario // "libre", .statut, .tokens_totaux] | @tsv' logs/missions.jsonl
```

### Choisir les fournisseurs

`LLM_PROVIDERS` vaut `oreus,gemini` par défaut. Par exemple,
`LLM_PROVIDERS=gemini,oreus` inverse la priorité. Une liste vide active les
règles locales. Le lanceur accepte aussi `--sans-oreus` et `--sans-llm`.

- Pour Oreus, renseigner `OREUS_API_KEY` et `OREUS_MODEL`. `OREUS_BASE_URL`
  vaut par défaut `https://app.oreus.ai`.
- Pour Gemini, renseigner `GEMINI_API_KEY`. `GEMINI_BASE_URL` et
  `GEMINI_MODEL` permettent de changer le point d'accès compatible OpenAI
  et le modèle par défaut (`gemini-3.5-flash-lite`).
- Pour ajouter un fournisseur compatible OpenAI, ajouter son nom à
  `LLM_PROVIDERS` et définir les variables `<NOM>_API_KEY`, `<NOM>_MODEL`
  et `<NOM>_BASE_URL` dans l'environnement du backend. Utiliser l'URL
  complète du point d'accès `chat/completions` si son préfixe diffère de `/v1`.

Un fournisseur sans clé est ignoré.

### En attente des modules voisins

`CameraSceneObserver` lit les caméras de la sandbox et appelle `observe()`. Le serveur MCP l'utilise : `observe_scene` renvoie donc la scène réelle, et `verify_result` passe par `SceneVerifier`. `SCENE_FILE` remplace les caméras pour un essai sans bras : le serveur garde alors `AlwaysSuccessVerifier`, car une vraie vérification sur une scène figée conclurait toujours à l'échec. `StaticSceneObserver` et `AlwaysSuccessVerifier` servent aux tests.

## Vérification du résultat (#10)

Envoyer les commandes ne suffit pas : `verification/verifier.py` relit la scène et la confronte à la consigne.

- **Saisie** (`verify_grasp`) : la caméra pince voit un objet de la bonne couleur, ou, vue du dessus, l'objet est vu au moins 3 cm plus haut qu'au départ (il suit la pince). Un objet d'une autre couleur dans la pince, un cube resté à sa place ou poussé à côté (toujours à hauteur de table) sont des échecs. Un cube qui n'est plus sur la table ne compte comme saisi que si le bras est sorti de l'image : sinon le bras peut le cacher. Un voisin identique déjà présent au même endroit n'est jamais pris pour la cible.
- **Dépôt** (`verify_placement`) : le centre du cube est dans le plateau visé (`on_tray` de la vision, sinon `TRAY_HALF_SIZE`), son dessus est sous `PLACED_TOP_Z_MAX` (sinon il est encore tenu), ni lui ni le plateau ne sont en partie cachés, et le cube choisi a bien quitté sa place (pas un cube identique à côté). Les ids de la vision changent d'une image à l'autre : l'objet est retrouvé par type, couleur et taille, le plateau par couleur et position.
- **Mission** (`verify_mission`) : saisie pour `pick_object`, dépôt de chaque action pour `move_object`. Pour un tri, les règles et les exceptions sont résolues sur la scène de départ (`planner.sort_assignments`), puis chaque cube du plan est retrouvé sur son plateau et chaque cube déjà rangé y est encore : un cube tombé, caché ou resté dans la pince fait échouer le tri.
- **Compte-rendu** (`build_report`) : phrase écrite à partir des faits seulement. Exemple : « Vu : 3 objets (…) et 1 plateau (bleu). Choisi : petit cube bleu (cube_blue_1), saisi en (0.200, 0.000) m, vers le plateau bleu (platform_blue_1), dépôt visé en (0.300, 0.150) m. Seconde observation : petit cube bleu absent du plateau bleu : le plus proche est à 10.0 cm de son centre. Résultat : échec. »

Branchement dans l'agent :

```python
from verification import GraspChecker, SceneVerifier

agent = Agent(
    api=api,
    observer=observer,
    verifier=SceneVerifier(api),                 # caméra pince pour une simple saisie
    grasp_check=GraspChecker(api, observer),     # contrôle entre saisie et dépôt
)
```

L'agent passe au vérificateur la scène et le plan de la tentative (`before=`, `plan=`). Avec `grasp_check`, il exécute action par action : saisie, contrôle de la prise, dépôt. `GraspChecker` lit la caméra pince ; si elle ne confirme pas, il sort le bras de l'image puis relit la vue du dessus. Une prise ratée redescend à la hauteur de saisie avant d'ouvrir la pince (sauf si la caméra pince l'a vue vide), sort le bras de l'image, puis la boucle observe à nouveau et replanifie. Un mouvement `success: false` déclenche `emergency_stop` puis le même chemin. Au plus `MAX_ATTEMPTS` tentatives, puis un échec explicite avec `last_error`. Sans `grasp_check`, saisie et dépôt s'enchaînent comme avant.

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
| Cube / balle | circularité 0,77 à 0,84 / 0,89 à 0,91, seuil 0,84 ; et surface du blob : balles 427 à 444 px, maximum 600 px |
| Cube en partie caché (`partial`) | face supérieure sous 500 px (petit) ou 1030 px (grand) |
| Plateau en partie caché (`partial`) | sous 9500 px (entier : 9989 à 10201 px) |

Les identifiants (`cube_blue_1`, `platform_red_1`…) sont numérotés de gauche à droite dans l'image. Un objet dont le centre tombe dans un plateau porte `on_tray`, dans sa détection et dans la `Scene`.

Des cubes collés de même couleur sont séparés : la profondeur distingue petits et grands, puis la surface donne leur nombre. Vérifié sur des images synthétiques, avec un écart de 0 à 5 mm. Sans image de profondeur, un petit cube collé à un grand n'est pas reconnu.

**Dégager le bras avant d'observer** : il cache des cubes et des bords de plateau. Ce qui reste visible est marqué `partial`. L'agent le fait après chaque dépôt et chaque échec de mouvement (`clear_view` : `SAFE_POSE`, puis base tournée de `OBSERVE_PAN_DEG`), jamais avant la première photo, car S9 interdit tout mouvement avant la réponse. Cette pose n'a pas encore été confirmée sur la sandbox.

Juste après la fermeture, `GraspChecker.before_lift()` utilise l'angle réel de la pince pour écarter une fermeture à vide. Il cherche ensuite la couleur du cube entre les mâchoires avec la caméra pince. À cette hauteur, la vue du dessus peut être masquée et une image du cube sous la pince peut tromper la caméra de la pince. La vue du dessus reste utilisée pour la vérification après mouvement.

Chaîne de calibration : `pixel (u, v) → profondeur → point caméra → base_link`.

- La caméra est à la verticale : la table donne 1009 mm sur toute l'image. Elle est à z = 0,989 m (1,009 − 0,02).
- Focale f = 945 px, mesurée sur ~80 cubes (côté en pixels × profondeur / hauteur).
- Axes : vers le haut de l'image = +x, vers la gauche = +y. Rotation résiduelle −2,5°, axe optique en (0,278 ; −0,004).
- 7 poses du bras, non alignées (x = 0,16 et 0,22 m ; y de −0,12 à +0,12 m) : **compter 1 à 2 cm d'erreur**. Sur des points tenus à l'écart du réglage : 1,07 cm au pire en retirant un point à la fois, 1,2 à 1,9 cm en prédisant l'après-midi avec le matin. Les 0,85 cm mesurés sur les points du réglage sont optimistes. Contrôle indépendant : `base_link` se projette en (648, 625), à ~1 cm de l'axe du moteur de base vu dans l'image.
- Le yaw de −2,5° est incertain : yaw = 0 donne 1,16 cm d'erreur max, à peine plus, et déplace le cube de S6 en (396, 404) de 2,2 cm. Aucune pose n'est mesurée au-delà de x = 0,22 m, alors que des objets sont vers 0,42 m. À refaire avec des poses plus lointaines : `capture` va maintenant jusqu'à x = 0,34 m.
- Limite : le bout des mâchoires n'est qu'un repère du point piloté. À pose égale, il bouge de ~17 px selon l'inclinaison de la pince. Les poses où la pince pointe vers le bas sont exclues (pointe invisible).
- Protocole reproductible : `python scripts/calibrate.py capture <dossier>`, noter le pixel du bout des mâchoires, puis `python scripts/calibrate.py fit <dossier>/points.json --write`. `capture` refuse un dossier déjà rempli, `fit` refuse des points confondus ou alignés.

À savoir pour le pick and place :

- `execute_pick()` et `execute_place()` attendent les coordonnées du bout des mâchoires en mode `joints` et celles du point piloté en mode `pose`. Le recul de 10,75 cm a été calibré pour la pince à peu près horizontale.
- Pour les mêmes angles au repos, `/kinematics/forward` et `/state/robot` renvoient des repères dont les positions diffèrent de 9,4 cm en x.
- `/state/robot` tombe régulièrement en erreur 500 ; recharger un scénario le relance pour un temps. Pas encore de point à x = 0,28 m pour cette raison.

### Portée horizontale pour les saisies et dépôts

En mode `joints`, le planificateur refuse avant mouvement tout plan dont la
cinématique inverse ne trouve pas un trajet d'approche et de descente. Le
rayon horizontal du bout des mâchoires est aussi borné par
`TOP_DOWN_MAX_RADIUS_M` (0,40 m par défaut) et par la boîte `WORKSPACE`.
En mode `pose`, la boîte s'applique au point piloté compensé.

Rayons atteignables par la cinématique locale, échantillonnés tous les
millimètres dans `base_link` avec le roulis par défaut (0°), une inclinaison
maximale de 35° et le décalage d'ouverture à 0. Les colonnes donnent les
extrémités mesurées dans trois directions avant l'application de
`WORKSPACE`. À ces hauteurs, le modèle ne trouve aucune solution strictement
verticale dans ces directions.

| Hauteur réglée | z | De face | À ±45° |
| --- | ---: | ---: | ---: |
| `GRASP_Z_SMALL` | 3,5 cm | 16,5 à 39,9 cm | 15,1 à 38,6 cm |
| `GRASP_Z_LARGE` | 6,0 cm | 18,2 à 39,0 cm | 16,8 à 37,8 cm |
| `APPROACH_Z` | 12,0 cm | 25,0 à 32,2 cm | 23,7 à 31,0 cm |
| `PLACE_Z` | 4,5 cm | 17,3 à 39,6 cm | 15,9 à 38,4 cm |

Les trois trajets complets, de l'approche à la saisie ou au dépôt, ont la
même enveloppe échantillonnée que l'approche dans ces directions. Les angles
du cube et le réglage de la mâchoire peuvent modifier la portée. La cible
de la démo en (0,261 ; −0,293) m est refusée pour son trajet d'approche.

#### Orientation imposée par `move_joints`

`robot/kinematics.py` reprend les dimensions du SO-101. Les rotations URDF proches d'un quart de tour sont arrondies pour traiter les
trois flexions dans un plan. Pour chaque inclinaison candidate, la base et le
roulis fixent le plan du bras et la direction des mâchoires. La loi des
cosinus donne les deux branches du coude ; la flexion du poignet complète
l'inclinaison visée. La recherche part de la verticale par pas d'au plus
0,25° et garde, sur la descente, une même inclinaison et une même branche.
Si la scène fournit `yaw_deg` en degrés dans `base_link`, le roulis aligne
l'axe de fermeture sur une face du cube, modulo 90°. Sinon il vaut 0°.
[URDF de référence](https://github.com/TheRobotStudio/SO-ARM100/blob/main/Simulation/SO101/so101_new_calib.urdf)

La validation par `POST /kinematics/forward` a comparé dix configurations,
dont quatre points d'une descente à (0,270 ; −0,060) m. La distance entre
`gripper_frame_link` et l'origine renvoyée par le service est de 10,857 à
10,951 mm. Exprimée dans le repère URDF terminal, la correction est
(−7,255 ; +8,096 ; 0) mm, avec une rotation de 87,2564° autour de son axe Z.
Après correction, les écarts mesurés sont de 0,002 à 0,082 mm en position
et au plus 0,00044° en orientation. Ces mesures comparent des poses du
modèle calculées sans mouvement.

`GRASP_MODE=joints` est le mode par défaut. Les points d'approche, de
descente et de remontée sont envoyés via `move_joints` et le repli utilise
la pose de sécurité habituelle. Après la fermeture, un échec du contrôle
rouvre la pince à la hauteur de saisie, remonte d'un pas et relance une
descente. Au deuxième échec, la pince s'ouvre et le bras remonte avant
le repli, puis la mission se termine en échec. `GRASP_MODE=pose` utilise
le pilotage cartésien historique pour
l'approche, la descente et la remontée, avec le même contrôle avant levée.

Pour le premier essai sur la sandbox, partir d'une cible à l'intérieur de
l'enveloppe, par exemple (0,27 ; −0,06) m, avec un trajet dégagé. Vérifier le
centrage sur un cube à `GRIPPER_OPEN` et régler `OPEN_JAW_OFFSET_M` en
mètres, signé le long de l'axe +X de `gripper_frame_link` (axe de
fermeture). La valeur initiale est zéro, à mesurer pour l'ouverture et la
taille de cube utilisées. Ajuster `GRIPPER_GRASP` pour qu'une fermeture
sur le cube s'arrête avant la consigne et contrôler le cadrage de la caméra
pince à la hauteur de saisie. Vérifier ensuite `GRASP_Z_SMALL`,
`GRASP_Z_LARGE`, `PLACE_Z` et `APPROACH_Z` sur les images de la
sandbox. `GRASP_STEP_M` (0,015 m) fixe l'espacement maximal entre cibles
et `GRASP_MAX_TILT_DEG` (45°) l'écart maximal à la verticale. Observer
la trajectoire entre deux cibles articulaires et le dégagement de la pince,
du cube et des autres objets. L'erreur de calibration de la vue du dessus
reste de l'ordre de 1 à 2 cm.

**Réglages retenus pour la portée.** Avec l'approche à 12 cm et 35°
d'inclinaison, le trajet complet n'était atteignable qu'entre 25 et 32 cm de
la base : l'approche, pas la saisie, limitait. Par défaut, `APPROACH_Z` vaut
désormais 0,08 m (au-dessus d'un grand cube d'environ 5 cm) et
`GRASP_MAX_TILT_DEG` 45° ; la cinématique inverse garde la pince la plus
verticale possible et n'incline qu'au besoin. La boîte `WORKSPACE` est élargie
(x ≤ 0,45 m, |y| ≤ 0,45 m) car elle s'applique au bout des mâchoires en mode
joints. Portée du trajet complet vers un petit cube, calculée avec
`vertical_path` :

| Direction | Plage atteignable |
|---|---|
| De face | 20,0 à 41,0 cm |
| ±45° | 18,5 à 40,0 cm |
| 60° | 17,5 à 39,0 cm |

`TOP_DOWN_MAX_RADIUS_M` (0,40 m) reste un plafond. Un cube à moins de
~18–20 cm de la base est hors de portée par le dessus.

## Lancer le projet

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pytest
```

S1 et S2, VPN connecté, sur deux seeds. Le verdict vient d'une nouvelle image :

```bash
python scripts/run_level1.py S1 --seed 1 --seed 2
python scripts/run_level1.py S2 --seed 1 --seed 2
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
