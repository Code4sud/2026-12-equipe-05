# Guide équipe 05 — Agentic Robotics Challenge

Hackathon IA **Code4Sud × Oreus**, L’Épopée, Marseille, **16–18 décembre 2026**.
Partenaires : Oreus, HPE, AMD, iQANTO. Sujet porté par iQANTO.
Dépôt : [Code4sud/2026-12-equipe-05](https://github.com/Code4sud/2026-12-equipe-05)
Doc hackathon : https://belugo.code4sud.fr/doc/

## Le but

Construire un **agent IA autonome** qui :

1. comprend une consigne en **français courant** ;
2. **observe** la scène (caméras RGB + profondeur) ;
3. **décide** quels objets déplacer, sans positions écrites en dur ;
4. **pilote** le bras simulé via l’API REST ;
5. **vérifie** le résultat et corrige, ou **demande une précision** si c’est ambigu.

Ce n’est pas un chatbot branché sur un bras. Le jury veut une boucle explicable : vu → choisi → commandé → vérifié.

Nom de projet actuel dans `projet.json` : **Avion3**.

## Ce que l’API fait, et ce que nous faisons

Sandbox iQANTO : bras **SO-101F** 6 axes + pince, **ROS 2 / Gazebo / MoveIt**.
Accès VPN **Tailscale**. Swagger : `/docs`. Contrat : `/openapi.json` (`IQ.Robotics.Sandbox` 0.1.0).

URL d’équipe (VPN) : `http://paiper-sandox.tail21cccc.ts.net:3012`
(le nom d’hôte a bien un « sandox » ; vérifier aussi `paiper-sandbox` si ça ne répond pas.)

| L’API fournit | Nous développons |
|---|---|
| État du robot, images, mouvements, reset, scénarios S1–S9, cinématique directe | Vision, français → JSON, choix d’objet, plan, sécurité, vérification, interface de démo |

Endpoints :

| Méthode | Chemin | Rôle |
|---|---|---|
| GET | `/state/robot` | État : `so101f.status`, `joints`, `pose`, `move` |
| POST | `/move/pose/manipulator` | Cible XYZ en mètres, repère `base_link` |
| POST | `/move/joints/manipulator` | Angles en degrés |
| POST | `/move/gripper` | Pince, degrés 0–94,9 |
| POST | `/move/stop` | Arrêt |
| GET | `/image/top/rgb` | Vue dessus couleur |
| GET | `/image/top/depth` | Profondeur 16 bits |
| GET | `/image/gripper/rgb` | Caméra pince |
| POST | `/sandbox/reset` | Redémarrage |
| POST | `/sandbox/scenario/{S1…S9}` | Charge la scène, body optionnel `{"seed": n}` |
| POST | `/kinematics/forward` | Pose de la pince à partir des articulations |

Limites cartésiennes : `x,y` ∈ [-0,5 ; 0,5] m, `z` ∈ [-0,02 ; 0,5] m. Origine `base_link` : **2 cm au-dessus de la table**.
Réponse reset/scénario : champ **`sucess`** (faute dans le schéma), pas `success`.

Oreus ou Gemini traduit la consigne en objectif JSON. Le backend Python valide, planifie et commande la sandbox.

## Architecture visée

```
Utilisateur + scène observée → traduction JSON (Oreus, Gemini ou règles locales)
                                          ↓
                     Backend Python (validation, clarification, plan, vérification)
                                          ↓
                               API sandbox → Gazebo / SO-101F
```

Formats d’échange (issue #2), à figer tout de suite :

- **Scène** : objets (`cube` / `ball`) et plateaux, positions en mètres `base_link`.
- **Consigne** : objectif structuré, **sans coordonnées**. `clarification_needed` si ambigu.
- **Plan** : étapes + waypoints déjà dans les limites du bras.
- **Résultat** : succès/échec, tentatives, erreur, phrase d’explication basée sur les faits.

## Les neuf scénarios

Les niveaux se cumulent. Mieux vaut S1–S6 solides que S8–S9 fragiles.

| ID | Niveau | Consigne type | Scène spawn (Swagger) | Succès |
|---|---|---|---|---|
| S1 | Manipulation | Dépose le cube bleu sur le plateau bleu | 3 petits cubes B/R/J + 1 plateau bleu clair | Cube bleu **sur** le plateau |
| S2 | Manipulation | Dépose le grand cube jaune sur le plateau de droite | 1 grand J, 1 petit J, 1 grand B + 3 plateaux | Le **grand** jaune, plateau le plus à droite |
| S3 | Compréhension | Range tous les cubes par couleur | 2 petits de chaque couleur + 3 plateaux | Chaque cube sur son plateau |
| S4 | Compréhension | Grands sur le rouge, petits sur le bleu | 3 grands + 3 petits couleurs aléatoires, plateaux R et B | Règle **taille**, pas couleur du cube |
| S5 | Spatial | Prends le bleu le plus près du jaune | 5 petits (3 B, 1 J, 1 R), **pas de plateau** | **Saisir** le bon cube (pas un dépôt) |
| S6 | Spatial | Troisième bleu à gauche du dernier jaune | 4 petits B + 2 petits J | Ordre gauche-droite réel |
| S7 | Spatial | Petits par couleur, **sauf** le bleu le plus à droite → plateau jaune | 3 B, 2 R, 2 J petits + 1 grand R + 3 plateaux | Exception appliquée |
| S8 | Autonomie | Range selon les **règles annoncées**, puis vérifie | 3 petits + 3 grands couleurs aléatoires + 3 plateaux | Règles dans la consigne + contrôle global |
| S9 | Autonomie | Range ; si ambigu, **demande avant d’agir** | 3 plateaux, 3–6 cubes, **2 balles** | Aucun `/move/*` avant la réponse |

Ne jamais coder les positions initiales. Relancer avec une autre `seed`.

## Notation (vendredi)

| Critère | Poids | Ce que ça veut dire |
|---|---|---|
| Réussite des missions | 30 % | Le résultat dans Gazebo correspond à la consigne |
| Autonomie | 20 % | L’agent enchaîne, et demande une précision si besoin |
| Explicabilité | 20 % | On voit décision, commande, vérification |
| Adaptabilité | 15 % | La scène change, rien n’est en dur |
| Fiabilité et sécurité | 15 % | Peu de collisions, arrêt si échec MoveIt |

Démo : **8 min** en direct **sans diaporama**, 3 scénarios dont le plus avancé réellement réussi, puis **5 min** de questions. Briefing pitch vendredi **9h00**. Fiches publiques révélées **vendredi 11h30**.

## Livrables

- Code dans ce dépôt, README avec l’architecture.
- `projet.json` + captures dans `captures/`.
- `video.mp4` à la racine, **< 50 Mo**, **sans voix**, 1080p H.264, 1–3 min, agent et robot côte à côte.
- Aucun secret (URL Tailscale, clés API) commité.

## Répartition à 4

Pôles (assigner un prénom chacun) :

| Pôle | Issues | Livrable |
|---|---|---|
| Robotique | #3, #6, jalon #11 | Client API + pick & place |
| Vision | #4, #5 | Détection + pixels → `base_link` |
| Agent | #2, #7, #8, #9, jalons #12–#14 | Formats, français, Oreus, planificateur |
| Intégration | #10, #15, #16 | Vérification, UI démo, README / vidéo / fiche |

Issues : https://github.com/Code4sud/2026-12-equipe-05/issues

### Dépendances

- **#2 Contrats** : tout le monde s’aligne aujourd’hui. L’agent les code.
- **#3 Client API** : bloque les vraies images (#4) et le bras (#6). Personne d’assigné de façon visible ; branche `testing/api-endpoint` déjà créée.
- **#5 Calibration** : attend #3 et #4.
- **#11 S1–S2** : attend #5 et #6. Le LLM n’est pas obligatoire : consigne JSON suffit.
- **#8 Oreus** : attend #7.
- **#12 et plus** : attendent un S1 qui passe, plus #9 et #10.

Peut avancer en parallèle **maintenant** : #2 et #7 (scènes fictives), #3, maquette #15, masques couleur #4.

## Calendrier

**Mercredi 16** — faire bouger le robot
Objectif : un cube pris et déposé **depuis notre code**.
#2, #3, #4, #5, #6, premier essai #11.

**Jeudi 17** — agent autonome
Objectif : S1–S6.
#7, #8, #9, #10, #12, #13, début #15.

**Vendredi 18** — fiabiliser et démontrer
#14 seulement si S1–S6 tiennent. #15, #16, vidéo, 8 minutes répétées.

## Bonus (après le cœur)

Pilotage à la voix. Mesure de la consommation des appels IA.

## Liens utiles

- Issues : https://github.com/Code4sud/2026-12-equipe-05/issues
- Pages : https://code4sud.github.io/2026-12-equipe-05/
- Oreus : https://oreus.ai/oreus-studio
- Recap jury déjà dans le dépôt : `pdf-recap.md` + `IQ_Agentic_Robotics_Challenge_Slide.pdf`
