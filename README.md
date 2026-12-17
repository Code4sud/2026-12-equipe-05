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
- Axes : vers le haut de l'image = +x, vers la gauche = +y. Rotation résiduelle −1,2°, axe optique en (0,2815 ; −0,0054).
- **Erreur résiduelle : 0,22 cm au maximum** sur 3 poses du bras. Contrôle indépendant : `base_link` se projette en (641, 629), sur l'axe du moteur de base visible dans l'image.
- Protocole reproductible : `python scripts/calibrate.py capture <dossier>`, noter le pixel du bout des mâchoires, puis `python scripts/calibrate.py fit <dossier>/points.json --write`.

À savoir pour le pick and place :

- Le point piloté par `/move/pose/manipulator` et renvoyé par `/state/robot` est environ **11,8 cm en arrière du bout des mâchoires**.
- `/kinematics/forward` ne donne pas la même pose que `/state/robot` pour les mêmes angles : 9,4 cm d'écart en x au repos.
- Les 3 points de calibration sont tous à x ≈ 0,22 m. Il faut les compléter par des points à x = 0,16 et 0,28 dès que `/state/robot` répond de nouveau. Il est tombé en erreur 500 pendant la mesure du 17/12.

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
