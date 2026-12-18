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

- Sans modèle, `parse_instruction` comprend les consignes S1 à S9 en local, et des règles libres (« les petits cubes rouges sur le plateau bleu, les grands sur le jaune »). Une phrase comprise à moitié est refusée.
- Avec un objet qui a `complete(prompt) -> str`, la réponse doit être ce JSON. Un JSON invalide est redemandé une fois, puis rejeté.
- `detect_ambiguity` compare l'objectif à la scène : objet absent, plateau absent, plusieurs cubes possibles, ou deux règles qui se contredisent. Dans ce dernier cas, rien ne doit bouger.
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

## Rangements (S3, S4, S7)

Une consigne de tri (`sort_objects`) passe par une boucle dédiée de l'agent (`Agent._run_sort`) :

1. fixer la destination de chaque objet sur la scène de départ, exceptions comprises. « Le plus à droite » désigne donc toujours le même cube, même après des déplacements (`agent/suivi_tri.py`) ;
2. déplacer **un seul** cube : le plus dégagé (`next_action`), pour limiter les collisions ;
3. réobserver : si le cube n'est pas vu sur son plateau, il est retenté seul, au plus `MAX_ATTEMPTS` fois, puis abandonné sans bloquer les autres ;
4. un cube caché ou hors de portée est signalé et sauté ;
5. à la fin, `SceneVerifier` compare une nouvelle image à la scène de départ pour tous les déplacements. Un seul cube non rangé donne un échec, et le compte-rendu liste les déplacements.

Lancement : `python scripts/run_level2.py S3 --seed 1`. Le serveur MCP n'utilise pas encore cette boucle : `move_robot` y exécute le plan complet.

### Grands cubes

`GRASP_Z_LARGE` vaut -5 mm en mode `joints` : 20 mm sous le dessus du cube, 15 mm au-dessus de la table. Pris en biais, un grand cube présente jusqu'à 49 mm, plus que les 44 mm de la pince ouverte. La vision mesure donc l'orientation de sa face (`yaw_deg`) et le poignet s'aligne dessus. Les dépôts sont espacés de `DROP_SPACING_LARGE` (4 cm) dès qu'un grand cube est en jeu. Pour un grand cube, la pince s'ouvre à 45° (`GRIPPER_OPEN_LARGE`) : à 30°, il se coinçait. Confirmé dans Gazebo sur une seule seed (S2, seed 1).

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

## Scénarios S5 à S9 (#13, #14)

```bash
python scripts/run_level3.py S5 --seed 1 --seed 3
python scripts/run_level3.py S8 --seed 1 --consigne "Les cubes rouges sur le plateau bleu, les bleus sur le jaune."
python scripts/run_level3.py S9 --seed 1 --reponse "Les cubes sur le plateau de leur couleur."
```

Le script réinitialise la sandbox avant chaque seed : charger un scénario laisse les objets du précédent sur la table. Il s'arrête si la page de démo de ce poste lance une mission, pour ne jamais piloter le bras à deux. Il ne voit pas les autres ordinateurs.

**S5, critère de succès.** S5 n'a aucun plateau : le geste attendu est une saisie seule, sans dépôt. Observé dans Gazebo le 17 décembre (seeds 1 et 3) : le cube reste dans la pince après la levée. La mission réussit si les deux contrôles passent :

1. l'objet choisi est le bleu dont le centre est le plus près du centre du jaune, en mètres dans `base_link`. Le compte-rendu donne sa distance et celle du suivant ;
2. ce cube est tenu : la caméra pince voit un objet de sa couleur, ou il a quitté la table, bras sorti de l'image.

**S6.** Même critère, avec le rang. « Dernier » est le plus à droite et « troisième à gauche » se compte depuis lui, selon `y` dans `base_link`. L'ordre de détection ne compte pas.

**S7.** L'exception est résolue d'abord, sur la scène de départ, et son cube est retiré de la règle générale.

**S8.** Les règles viennent de la consigne. Le verdict passe chaque objet en revue : sur le plateau de sa règle, ou « hors des règles ». Un cube mal posé est repris seul, au plus `MAX_ATTEMPTS` fois.

**S9.** Sans règles, ou avec plusieurs objets possibles, l'agent pose une question et n'envoie aucun `/move/*`. `Agent.answer` reprend la mission avec la réponse. Le journal montre `ask_clarification`, `user_answer`, puis les mouvements. Après `MAX_ATTEMPTS` réponses incomprises, la mission s'arrête. Les balles restent en place, sauf si une règle les vise.

S6 à S9 sont testés sur des scènes enregistrées et un bras simulé. Dans Gazebo, le 18 décembre, règles locales, photo finale contrôlée : S5 seed 1 réussi ; S9 seed 1 réussi avec « Les cubes rouges sur le plateau rouge, laisse les autres objets en place. » (un cube à déplacer). S9 seed 1 a échoué avec les cubes bleus vers le plateau bleu, déjà occupé, et la sandbox est tombée pendant l'essai. S6, S7, S8 et le tri complet de S9 restent à essayer avec ce code.

`run_level3.py` écarte le bras du champ de la caméra avant de donner la consigne. Ces deux mouvements de préparation précèdent la question de S9 ; l'agent, lui, n'en commande aucun avant la réponse.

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

**Dégager le bras avant d'observer** : il cache des cubes et des bords de plateau. Ce qui reste visible est marqué `partial`. L'agent le fait après chaque dépôt et chaque échec de mouvement (`clear_view` : `SAFE_POSE`, puis base tournée de `OBSERVE_PAN_DEG`), jamais avant la première photo, car S9 interdit tout mouvement avant la réponse. Sur S1, la rotation à 90° dégage la zone de travail sur les vues du dessus.

Juste après la fermeture, `GraspChecker.before_lift()` utilise l'angle réel de la pince pour écarter une fermeture à vide. Il cherche ensuite la couleur du cube entre les mâchoires avec la caméra pince. À cette hauteur, la vue du dessus peut être masquée et une image du cube sous la pince peut tromper la caméra de la pince. La vue du dessus reste utilisée pour la vérification après mouvement.

Chaîne de calibration : `pixel (u, v) → profondeur → point caméra → base_link`.

- La caméra est à la verticale : la table donne 1009 mm sur toute l'image. Elle est à z = 0,989 m (1,009 − 0,02).
- Focale f = 945 px, mesurée sur ~80 cubes (côté en pixels × profondeur / hauteur).
- Axes de la vue du dessus, vers le haut = +x et vers la gauche = +y.
- En mode `joints`, quatre images du doigt fixe à pince fermée, aux positions mesurées jusqu’à x = 0,404 m et |y| = 0,301 m, donnent un yaw de −0,2° et un axe optique en (0,2603 ; −0,0020) m. La pose du doigt est calculée par `forward(joints, frame="sandbox")` après stabilisation. La pointe est relevée sur la silhouette, pince horizontale. Résidu maximal de 1,13 mm sur les quatre poses et 1,50 mm en retirant chaque pose à tour de rôle. Ces valeurs ne mesurent pas la précision de la prise en mouvement.
- Pour refaire le calcul, lancer `python scripts/calibrate.py fit tests/fixtures/calibration/doigt.json`. Le champ `frame: sandbox` impose un recul nul lors de cet ajustement. Ajouter `--write` pour enregistrer les extrinsèques.
- Le mode `pose` garde son réglage conjoint historique de recul et de projection dans `pose_extrinsics` (yaw −2,5°, axe en (0,2778 ; −0,0039) m). Les sept poses à x ≤ 0,22 m donnaient jusqu’à 1,07 cm d’erreur en validation croisée. Pour cette méthode, lancer `python scripts/calibrate.py capture <dossier>`, relever les pixels puis `python scripts/calibrate.py fit <dossier>/points.json --write`.

À savoir pour le pick and place :

- `execute_pick()` et `execute_place()` attendent les coordonnées du bout des mâchoires en mode `joints` et celles du point piloté en mode `pose`. Le recul de 10,75 cm a été calibré pour la pince à peu près horizontale.
- Pour les mêmes angles au repos, `/kinematics/forward` et `/state/robot` renvoient des repères dont les positions diffèrent de 9,4 cm en x.
- `/state/robot` tombe régulièrement en erreur 500. En cas d’erreurs répétées, réinitialiser la sandbox puis recharger le scénario.

### Portée horizontale pour les saisies et dépôts

En mode `joints`, le planificateur refuse avant mouvement tout plan dont la
cinématique inverse ne trouve pas un trajet d'approche et de descente. Le
rayon horizontal du bout des mâchoires est aussi borné par
`TOP_DOWN_MAX_RADIUS_M` (0,41 m par défaut) et par la boîte `WORKSPACE`.
En mode `pose`, la boîte s'applique au point piloté compensé.

Mesures historiques avant recalibration. Rayons atteignables par la cinématique locale, échantillonnés tous les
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

**Mesure des mâchoires dans Gazebo le 17 décembre.** Sur les vues du dessus,
pince horizontale, le doigt fixe coïncide à quelques millimètres près avec
le repère de `/kinematics/forward`. L’ouverture est transversale à roulis nul,
le long de l’axe X de ce repère (rotation de 87,2564° par rapport à l’URDF).
À 30°, les extrémités sont espacées de 56 px à 0,74 m de profondeur,
soit 44 mm. On retient `GRIPPER_OPEN=30` et `OPEN_JAW_OFFSET_M=-0.022`.
À 60°, l’espacement atteignait environ 82 mm et le doigt mobile sortait
du champ de la caméra pince. À 20°, le passage intérieur restait de 28 mm,
plus large qu’un petit cube de 25 mm. À 0°, il tombe à environ 2 mm.
La consigne de fermeture `GRIPPER_GRASP=0` permet donc de tester le blocage
avant la butée. Une fermeture sans blocage est un échec.

**Réglages retenus pour la portée.** Avec l'approche à 12 cm et 35°
d'inclinaison, le trajet complet n'était atteignable qu'entre 25 et 32 cm de
la base : l'approche, pas la saisie, limitait. Par défaut, `APPROACH_Z` vaut
désormais 0,08 m (au-dessus d'un grand cube d'environ 5 cm) et
`GRASP_MAX_TILT_DEG` 45° ; la cinématique inverse garde la pince la plus
verticale possible et n'incline qu'au besoin. La boîte `WORKSPACE` est élargie
(x ≤ 0,45 m, |y| ≤ 0,45 m) car elle s'applique au bout des mâchoires en mode
joints. Portée historique avant correction d'ouverture et de hauteur, calculée avec
`vertical_path` :

| Direction | Plage atteignable |
|---|---|
| De face | 20,0 à 41,0 cm |
| ±45° | 18,5 à 40,0 cm |
| 60° | 17,5 à 39,0 cm |

`TOP_DOWN_MAX_RADIUS_M` (0,41 m) reste un plafond, vérifié sur la pointe avancée par la compensation d'inclinaison. Un cube à moins de
~18–20 cm de la base est hors de portée par le dessus.

### Hauteur des petits cubes dans Gazebo

En mode `joints`, `GRASP_Z_SMALL=-0.010` m place le bout des doigts 10 mm
au-dessus de la table (−20 mm) et 15 mm sous le dessus du cube (+5 mm,
profondeur 984 mm). À +35 mm les doigts s'arrêtaient 30 mm trop haut.
Le 17 décembre sur S1, les seeds 2 et 3 ont maintenu le cube à la levée
avec une ouverture mesurée de 17,5° pour une consigne de fermeture à 0°.
La seed 1 a glissé malgré cette hauteur. Le mode cartésien conserve son
ancienne consigne de +35 mm pour le point piloté.

**Compensation de l'inclinaison.** Sur S1 seed 1, avec les doigts centrés
à leur extrémité, l'écart à l'approche était de 2 mm. À la fermeture,
le cube a glissé de 26 mm et la pince s'est refermée à 1,4°. Le planificateur
projette maintenant l'axe des doigts entre le dessus du petit cube mesuré
et le bout de la pince. Il avance la pointe de la composante horizontale
de cette projection, puis valide le trajet corrigé. Pour cette scène, 15 mm
de hauteur et 25,25° d'inclinaison donnent 7,1 mm d'avance. La pince est
restée à 17,5° avec le cube visible après la levée. L'écart à l'approche
mesure toujours la distance entre la pointe et le centre du cube, avance
comprise. Le survol sans contact vise le centre sans cette correction.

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

### Banc sans interface et survol

La démo doit être joignable sur le port 8791 et libre. Chaque script prend
un verrou local commun et contrôle `mission.running` et `mission.loading`
avant chaque POST. Un refus ou une démo inaccessible interdit la commande.
Utiliser une seule sandbox à la fois. Après deux erreurs 500 consécutives
sur l'état du robot ou un `START_STATE_INVALID`, le script réinitialise la
sandbox et recharge la scène si son identifiant est connu. En cas d'échec
lié à ce blocage, le banc rejoue une seule fois la même seed. Le champ
`interruption` du nouveau rapport conserve la cause, la durée et le chemin
du premier essai. La moyenne par seed utilise le dernier essai et exclut
le temps de réinitialisation.

```bash
.venv/bin/python scripts/survol.py
.venv/bin/python scripts/banc.py --scenario S1 --seeds 1 2 3 --sans-llm --saisie-seule
.venv/bin/python scripts/banc.py --scenario S1 --seeds 1 2 3 --sans-llm
```

Le survol utilise la scène courante. Il dégage la vue, ouvre la pince,
vise chaque cube accessible à z = 0,08 m en une commande articulaire et
revient au repos. Un centre masqué ou hors de portée est signalé.
Le diagnostic demande trois mesures et distingue un biais suivant l'axe
des doigts d'un écart croissant avec le rayon. Il ne modifie aucun réglage.

Le banc recharge chaque seed. `--consigne "…"` remplace la phrase de
`pdf-recap.md`. Sans `--sans-llm`, il utilise les fournisseurs présents dans
l'environnement et les règles locales en secours. Il ne lit pas le fichier
`.env`. Avec `--saisie-seule`, il contrôle la première prise sur place après
la levée et laisse le cube dans la pince en cas de réussite.

Chaque dossier de `logs/banc/` contient les PNG bruts des deux caméras,
la profondeur et les vues du dessus annotées. Le carré jaune indique la
détection initiale, la croix magenta la visée et le cercle vert le milieu
estimé des doigts projeté à la hauteur du cube. La mesure utilise la croix
noire du boîtier, visible même lorsque les doigts sont masqués. Sa position
mesurée sur la pose inclinée p6 vaut (−12,1, +66,9, −103,8) mm dans le
repère du service. L'orientation et l'ouverture viennent de l'état publié.
Les vues et l'état sont lus successivement, ce qui limite la précision en
mouvement. Si le repère manque, la mesure reste indisponible.
`cube_camera_pince_px` donne le décalage du centre de la zone de couleur
la plus proche du centre image, positif vers la droite et vers le bas.

Le banc écrit `captures.json` au fil de l'essai, puis `rapport.txt` et
`rapport.json` par seed. `bilan.txt` et `bilan.json` dans le premier dossier
résument la série. La durée va de l'appel à `process_instruction` à son
verdict. Elle inclut les captures intermédiaires, le chargement est chronométré
à part. Un code de sortie non nul signale une série incomplète ou un échec.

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
