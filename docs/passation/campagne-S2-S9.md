# Campagne S2 à S9 dans Gazebo · 17 décembre 2026

> Copie versionnée d'un rapport généré dans `logs/banc/` (non versionné). Les liens vers les photos, les journaux et les JSON ne marchent que sur le poste qui a lancé les essais.

**0 scénario validé sur 8. 4 succès sur 24 essais lancés.** Les succès viennent tous de S5 et S6, les prises de cube sans dépôt. Aucun essai n'a été omis ni rejoué : 24 essais sur 24 ont été lancés, chacun une seule fois. Aucun blocage n'a nécessité de reset.

| Essais lancés | Succès | Réussites partielles (S9) | Échecs d'exécution | Refus de plan | Incidents techniques | Non exécutés |
|---:|---:|---:|---:|---:|---:|---:|
| 24 | 4 | 3 | 3 | 12 | 2 | 0 |

## Conditions

- Branche `test/10+15`, SHA `6ebf68a`, aucune modification locale. Seuls `logs/` et ce dossier de campagne ont été écrits.
- **Règles locales**, l'équivalent de `--sans-llm`. On mesure la chaîne mission, vision et robotique, pas Oreus ni Gemini.
- Chaque seed a passé une seule fois par `scripts.banc._tentative`, sous `scripts.essais.exclusivite()`, avec `ClientEssai(http_timeout=90)`. Le pilote est [pilote.py](pilote.py) et l'état de chaque seed est dans [etat.json](etat.json). La fonction `essai()`, qui peut rejouer une mission, n'a pas été utilisée.
- S5 et S6 ont tourné en saisie seule, sans dépôt. S9 a utilisé un pilote dédié : même agent sur les deux tours, aucun mouvement autorisé au premier tour, réponse simulée « Range tous les cubes sur les plateaux de même couleur. ».
- **Hypothèse S8.** Le PDF ne précise pas les règles annoncées. J'ai donc utilisé la consigne « Range tous les cubes sur les plateaux de même couleur, puis vérifie le résultat. »
- **Tests hors ligne : 368 réussis** (`pytest -q`). Ils sont indépendants des résultats Gazebo.

## Résultats par scénario

| Scénario | Seed 1 | Seed 2 | Seed 3 | Score | Statut | Durée moy. des succès (hors chargement) | Cause principale des échecs |
|---|---|---|---|---:|---|---:|---|
| S2 | échec | échec | échec | 0/3 | non validé | — | Saisie du grand cube ratée : la pince se ferme à environ 60 mm (`GRASP_Z_LARGE`) |
| S3 | refus | refus | refus | 0/3 | non validé | — | Objet partiellement caché ou deux plateaux de même couleur, et tout le plan est refusé |
| S4 | refus | refus | refus | 0/3 | non validé | — | Objet partiellement caché (plateau posé sur un cube, pince au repos, pile) |
| S5 | **succès** | incident | **succès** | 2/3 | non validé | 99,5 s | Timeout HTTP de 90 s de la sandbox pendant la descente |
| S6 | **succès** | refus | **succès** | 2/3 | non validé | 96,6 s | Bon cube, mais refusé car hors de portée (x = 0,151 m) |
| S7 | incident | refus | refus | 0/3 | non validé | — | Scène non rechargée, exception visant un cube absent, cube hors de portée |
| S8 | refus | refus | refus | 0/3 | non validé | — | Deux plateaux jaunes et deux bleus : « plusieurs plateaux yellow » |
| S9 | partielle | partielle | partielle | 0/3 | non validé | — | Question correcte, puis grand cube raté ou balle prise pour un cube |

**S9 : le dialogue marche, l'exécution ne suit pas.** Les trois seeds posent la question « Quelles règles dois-je appliquer pour ranger les objets ? » sans aucun POST `/move/*` avant la réponse. Le second tour échoue ensuite : deux fois sur la saisie d'un grand cube, une fois parce que les balles sont détectées comme des grands cubes. Les balles n'ont jamais été reconnues comme telles, donc le critère « les balles restent en place » n'a pas pu être vérifié. Dans S9 seed 2, elles n'ont pas bougé, mais seulement parce que tout le plan a été refusé.

## Détail par essai

Les photos et journaux de chaque essai sont dans `logs/banc/<dossier>/`. Les chemins complets, la première erreur, les étapes et les journaux de mission sont dans [rapport.json](rapport.json).

| Essai | Consigne | Verdict | Charg. | Mission | Tentatives / reprises | Première erreur ou constat | Dossier |
|---|---|---|---:|---:|---|---|---|
| S5-1 | Prends le cube bleu situé le plus près du cube jaune. | succès | 32,8 s | 104,9 s | 1 / 0 | Bleu le plus proche, à 0,124 m du jaune. Tenu après la levée. | [S5_seed1](../2026-12-17_213424_201561_S5_seed1/03_levee_gripper_rgb.png) |
| S5-2 | idem | incident | 31,9 s | 155,5 s | 1 / 0 | Bon cube visé. Timeout de lecture de 90 s sur `/move/joints` pendant la descente. Environ 7 min de latence ensuite pour les captures finales. | [S5_seed2](../2026-12-17_213644_180181_S5_seed2/) |
| S5-3 | idem | succès | 33,7 s | 94,1 s | 1 / 0 | Bleu le plus proche, à 0,087 m. Tenu après la levée. | [S5_seed3](../2026-12-17_214648_786012_S5_seed3/03_levee_gripper_rgb.png) |
| S6-1 | Prends le troisième cube bleu à gauche du dernier jaune. | succès | 32,5 s | 98,0 s | 1 / 0 | « Dernier jaune » compris comme le plus à droite, +y à gauche. 3ᵉ bleu = `cube_blue_2`. Tenu. | [S6_seed1](../2026-12-17_214858_197596_S6_seed1/03_levee_gripper_rgb.png) |
| S6-2 | idem | refus | 32,4 s | 0,6 s | 1 / 0 | Bon cube visé, mais refusé hors de portée à (0,151 ; 0,106) m, pince à 45° au maximum. | [S6_seed2](../2026-12-17_215109_811863_S6_seed2/) |
| S6-3 | idem | succès | 6,5 s | 95,2 s | 1 / 0 | 3ᵉ bleu = `cube_blue_2`. Tenu. | [S6_seed3](../2026-12-17_215143_740444_S6_seed3/03_levee_gripper_rgb.png) |
| S9-1 | Exécute le rangement ; si la consigne est ambiguë… | partielle | 33,9 s | 144,7 s | 1 / 1 | Question posée, 0 mouvement. Puis grand cube rouge raté deux fois. | [S9_seed1](../2026-12-17_215326_707755_S9_seed1/) |
| S9-2 | idem | partielle | 35,0 s | 2,8 s | 3 / 0 | Question posée, 0 mouvement. Puis balles vues comme `cube_blue_3` et `cube_yellow_4`, marquées cachées : plan refusé. | [S9_seed2](../2026-12-17_215651_409995_S9_seed2/01_initiale_top_rgb.png) |
| S9-3 | idem | partielle | 11,3 s | 141,4 s | 1 / 1 | Question posée, 0 mouvement. Puis même grand cube rouge raté. | [S9_seed3](../2026-12-17_215732_506561_S9_seed3/) |
| S2-1 | Dépose le grand cube jaune sur le plateau de droite. | échec | 33,6 s | 134,3 s | 1 / 1 | Bon cube et plateau le plus à droite. Pince fermée à 61 mm, prise ratée. | [S2_seed1](../2026-12-17_220010_847613_S2_seed1/) |
| S2-2 | idem | échec | 39,8 s | 134,8 s | 1 / 1 | Idem, plateau `platform_yellow_2`. | [S2_seed2](../2026-12-17_220300_290874_S2_seed2/) |
| S2-3 | idem | échec | 34,5 s | 157,7 s | 1 / 1 | Idem. | [S2_seed3](../2026-12-17_220556_302765_S2_seed3/) |
| S3-1 | Range tous les cubes sur les plateaux de même couleur. | refus | 36,0 s | 1,8 s | 3 / 0 | Plateau jaune posé en biais sur un cube bleu. | [S3_seed1](../2026-12-17_220909_751085_S3_seed1/01_fin_top_rgb.png) |
| S3-2 | idem | refus | 14,3 s | 1,7 s | 3 / 0 | « plusieurs plateaux yellow » | [S3_seed2](../2026-12-17_220948_477214_S3_seed2/01_fin_top_rgb.png) |
| S3-3 | idem | refus | 9,7 s | 1,4 s | 3 / 0 | Grappe de trois cubes en contact, grand bleu marqué caché. | [S3_seed3](../2026-12-17_221005_721893_S3_seed3/01_fin_top_rgb.png) |
| S4-1 | Mets les grands cubes sur le plateau rouge et les petits sur le bleu. | refus | 14,0 s | 1,2 s | 3 / 0 | Plateau bleu posé sur un grand cube bleu. Règle de taille bien comprise. | [S4_seed1](../2026-12-17_221017_827707_S4_seed1/01_fin_top_rgb.png) |
| S4-2 | idem | refus | 9,0 s | 1,7 s | 3 / 0 | Petit bleu sous la pince au repos. La vue n'est jamais dégagée. | [S4_seed2](../2026-12-17_221033_866294_S4_seed2/01_fin_top_rgb.png) |
| S4-3 | idem | refus | 12,3 s | 1,5 s | 3 / 0 | Pile de cubes, grand jaune à z = 50 mm. | [S4_seed3](../2026-12-17_221045_644280_S4_seed3/01_fin_top_rgb.png) |
| S7-1 | Range les petits cubes par couleur, sauf le bleu le plus à droite… | incident | 1,2 s | 0,5 s | 0 / 0 | Scène identique à S4-3, chargement anormalement court. Question « Je ne vois pas de plateau jaune. » | [S7_seed1](../2026-12-17_221100_867366_S7_seed1/01_fin_top_rgb.png) |
| S7-2 | idem | refus | 9,6 s | 1,4 s | 3 / 0 | Aucun petit bleu dans la scène : l'exception vise un objet absent. | [S7_seed2](../2026-12-17_221104_301528_S7_seed2/01_fin_top_rgb.png) |
| S7-3 | idem | refus | 7,3 s | 1,0 s | 1 / 0 | `cube_red_4` hors de portée (x = 0,163 m) : tout le plan est refusé. | [S7_seed3](../2026-12-17_221116_125328_S7_seed3/) |
| S8-1 | Range tous les cubes sur les plateaux de même couleur, puis vérifie le résultat. | refus | 9,7 s | 1,6 s | 3 / 0 | « plusieurs plateaux yellow » | [S8_seed1](../2026-12-17_221126_173711_S8_seed1/) |
| S8-2 | idem | refus | 9,0 s | 1,4 s | 3 / 0 | idem | [S8_seed2](../2026-12-17_221138_412890_S8_seed2/) |
| S8-3 | idem | refus | 14,3 s | 1,5 s | 3 / 0 | idem | [S8_seed3](../2026-12-17_221150_155743_S8_seed3/) |

Les durées de mission sont hors chargement. Dans S9, la durée est celle du second tour, le premier tour durant moins de 0,4 s. Une reprise de saisie est une réapproche interne pendant la même mission, pas un nouvel essai. Pour les quatre succès, les vues après levée ont été examinées : un cube bleu est entre les doigts et il manque un bleu sur la table.

## Ce qui est démontré

1. **La compréhension et la sélection sont correctes dans tous les essais exploitables.** Cela couvre le plus proche (S5), le rang par rapport au dernier élément (S6), le grand jaune et le plateau le plus à droite (S2), la règle de taille (S4), l'exception (S7) et la question de S9.
2. **Les grands cubes ne sont jamais saisis : 0 sur 10 fermetures, dans 5 essais.** La pince se ferme à 58–62 mm de hauteur, contre −5 mm pour un petit cube, alors que le centrage XY à l'approche est bon (0,5 à 4,4 mm). La valeur `GRASP_Z_LARGE = 0.060` ([config/settings.py:134](../../../config/settings.py)) n'a pas été recalée quand `GRASP_Z_SMALL` est passé à −0,010 pour le mode articulaire.
3. **Un seul objet douteux suffit à refuser tout le plan** : objet partiellement caché, deux plateaux de même couleur, ou un cube hors de portée. Cela cause 12 refus sur 24 essais, tous en moins de 2 s et sans aucun mouvement.
4. **La vision ne reconnaît pas les balles.** Dans S9 seed 2, elles sont classées comme grands cubes.

## Hypothèses à vérifier

- Les scènes générées présentent des défauts : plateaux posés en biais sur des cubes (S3-1, S4-1, S7-2) et cubes empilés vers (0,22 ; 0,12) m. Un objet revient à cet endroit dans 16 scènes sur 24, d'où le soupçon d'un point d'apparition par défaut de la sandbox.
- S7 seed 1 a probablement observé la scène précédente : chargement de 1,2 s et scène identique à S4-3. Si c'est le cas, l'appel à `load_scenario` peut rendre la main avant que la scène ne soit remplacée.
- La réduction de `GRASP_Z_LARGE` (estimée vers 0,00 à 0,005 m d'après la géométrie des petits cubes) n'a pas été testée : le code ne devait pas être modifié pendant la campagne.

## Trois corrections à prioriser

1. **Recaler `GRASP_Z_LARGE` pour le mode articulaire et le valider par un survol des grands cubes.** C'est un réglage, et il débloquerait directement S2 et le second tour de S9 (5 essais sur 24), puis les grands cubes de S3, S4 et S8.
2. **Rendre le planificateur de tri tolérant.** Choisir le plateau de bonne couleur le plus proche quand il y en a plusieurs (S3-2, S8 ×3). Traiter d'abord les objets visibles et accessibles, puis réobserver au lieu de tout refuser (S3, S4, S7-3). Ignorer une exception qui vise un objet absent, ou poser une question (S7-2). Cela concerne 9 essais sur 24.
3. **Corriger la vision des balles et le dégagement de vue.** Classer les sphères comme `ball` (S9). Quand un objet est caché par la pince au repos, dégager le bras avant de réobserver : sinon les trois réobservations restent identiques (S4-2, et le même cube caché sous la pince dans S6-2, S3-2 et S8).

## Démo de huit minutes

Seuls S5 et S6 sont montrables aujourd'hui (2 sur 3 chacun, environ 1 min 40 de mission plus 30 s de chargement). S9 peut servir pour la partie dialogue : le premier tour, question sans mouvement, a été conforme 3 fois sur 3. Il faut alors arrêter la démonstration avant l'exécution, ou corriger la saisie des grands cubes. S1, validé lors d'une campagne précédente, reste hors de cette mesure. S2, S3, S4, S7 et S8 ne sont pas présentables en l'état.
