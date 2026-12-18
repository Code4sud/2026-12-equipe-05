# Contexte pour reprendre le projet

Équipe 05, hackathon Code4Sud × Oreus, L'Épopée, Marseille, 16-18 décembre 2026. Dépôt GitHub `Code4sud/2026-12-equipe-05`. Sujet iQANTO : un agent lit une consigne en français et fait agir un bras simulé SO-101F (ROS 2, Gazebo, MoveIt).

Ce fichier décrit l'état au jeudi 17 décembre au soir. Il ne contient aucune clé. Les secrets sont dans `.env`, ignoré par git.

## But

Transformer une phrase en mouvements sûrs, puis prouver le résultat par une nouvelle image.

Le modèle ne choisit pas les coordonnées. Il choisit parmi six outils. Le Python parse la phrase, planifie, vérifie le volume de travail et parle seul à la sandbox.

Outils : `observe_scene`, `detect_objects`, `move_robot`, `control_gripper`, `verify_result`, `ask_clarification`.

`move_robot` n'accepte qu'un `plan_id` déjà calculé, ou aucun argument. `control_gripper` n'accepte que `open` ou `closed`. Un argument `x`, `y`, `z`, un angle ou une URL est refusé avant tout envoi.

## Où est le code

Racine locale : le dépôt `2026-12-equipe-05`. Branche de travail : `main`, alignée sur `origin/main` (dernier merge vu : #30, pince et réponses 500 de la sandbox).

| Rôle | Fichier |
|---|---|
| Contrats | `agent/models.py` |
| Phrase française vers `Instruction` | `agent/nlp_parser.py`, `agent/memory.py` |
| `Instruction` + `Scene` vers `Plan` | `agent/planner.py` |
| Boucle d'outils et journal | `agent/agent.py` |
| Caméras | `agent/perception.py` (`CameraSceneObserver`) |
| « Le cube est-il sur le plateau ? » | `agent/verifier.py` |
| S1 et S2 de bout en bout | `agent/scenarios.py`, `scripts/run_level1.py` |
| Adaptateur HTTP Oreus | `agent/oreus.py` |
| Serveur MCP pour l'agent Studio | `agent/mcp_server.py` |
| Client sandbox | `robot/robot_api.py` |
| Pick and place | `robot/robot_controller.py` |
| Limites et hauteurs | `config/settings.py`, `config/calibration.json` |
| Vision pixels vers mètres | `vision/vision.py`, `vision/calibration.py` |

Tests : `.venv/bin/python -m pytest -q` depuis la racine. Il y a un interpréteur dans `.venv`.

## Comment une phrase devient un mouvement

1. La consigne devient une `Instruction` (`move_object`, `pick_object` ou `sort_objects`). Aucune coordonnée. Si la cible est ambiguë, `clarification_needed` bloque tout mouvement.
2. `observe_scene` lit `/image/top/rgb` et `/image/top/depth`, puis `vision.observe` plus la calibration produisent une `Scene` en mètres, repère `base_link`.
3. Le planificateur choisit l'objet et le plateau. +y est à gauche du robot. Le point envoyé au bras est en retrait de `TIP_OFFSET_M` (10,8 cm) : MoveIt pilote un point en arrière du bout des mâchoires.
4. `execute_pick` enchaîne approche, ouverture de la pince, descente, fermeture, remontée. `execute_place` dépose puis se replie.
5. Une nouvelle image décide du succès. `verify_deposit` exige que l'objet désigné soit sur le plateau désigné (`on_tray` ou distance au centre inférieure à `TRAY_HALF_SIZE`).

Deux façons de lancer :

- Sans modèle, et avec un vrai verdict : `PYTHONPATH=. .venv/bin/python scripts/run_level1.py S1 --seed 1`. Le script recharge le scénario, sort le bras du champ de la caméra, exécute, reprend une photo.
- Avec Oreus : un agent Studio (« Pilote SO-101F ») appelle le serveur MCP. Le serveur tourne avec `.venv/bin/python -m agent.mcp_server`. Oreus n'est pas sur le VPN, donc un tunnel public (`cloudflared tunnel --url http://127.0.0.1:8000`) expose `https://<nom>.trycloudflare.com/mcp`. L'en-tête `Authorization: Bearer <MCP_TOKEN>` vient de `.env`.

Le serveur MCP, lui, vérifie encore avec `AlwaysSuccessVerifier`. Il répond « réussi » même si le cube n'a pas bougé. Le script `run_level1.py` utilise `verify_deposit`. Ne pas confondre les deux messages.

## Sandbox

Pas de clé API. L'accès est le VPN Tailscale. URL par défaut : `http://paiper-sandox.tail21cccc.ts.net:3012` (`SANDBOX_BASE_URL`). Le champ de succès de l'API s'écrit `sucess`.

Caméra du dessus : 1280×720. Table vide vue à environ 1009 mm de profondeur. Cette vue n'est pas la fenêtre Gazebo : le bras debout au centre cache les cubes, et la vision renvoie alors zéro objet alors que l'écran en montre trois.

## Oreus

Inférence : `POST https://app.oreus.ai/api/v1/external/inference/chat/completions`.

Une clé de modèle accepte `tools`. Une clé d'agent ignore `tools` : les outils doivent être enregistrés sur l'agent dans Studio, via MCP. L'équipe a créé l'agent Studio et une clé d'agent. `GET /api/v1/external/inference/models` avec cette clé a renvoyé l'identifiant `hackathon-team-5.pilote-so-101f.1`. Le mettre dans `OREUS_MODEL`. Le nom affiché `Qwen3.6-35B-A3B` est refusé ; l'identifiant accepté pour une clé de modèle était `qwen3.6-35b-a3b`.

Variables : `OREUS_BASE_URL`, `OREUS_API_KEY`, `OREUS_MODEL`. Ne jamais les commiter.

## Ce qui est fait

Sur `main`, par l'équipe :

- Contrats, client HTTP, contrôleur, vision, calibration, parseur français, mémoire, planificateur, boucle d'agent, adaptateur Oreus.
- Serveur MCP des six outils et branchement des caméras (`CameraSceneObserver`).
- Missions S1 et S2 (`run_level1.py`) avec vérification par une nouvelle image. Revue d'Evan intégrée (dépôts distincts, ordre gauche-droite, mémoire qui revalide).
- Correctif pince (#30) : la pince s'ouvre avant la descente, et le client encaisse mieux les HTTP 500 et la lenteur.

Les tests automatiques passaient (188) avant les commits du soir sur le client sandbox. Les relancer après un `git pull`.

Branches vues sur le remote, pas forcément fusionnées : `feat/10-verification-resultat`, `feat/12-scenarios-s3-s4`, `feat/15-interface`, `test/10+15`.

## Ce qui bloque

Ces constats viennent d'essais réels le 17 décembre. La sandbox et le tunnel changent d'une heure à l'autre.

- **S1 n'a pas été menée jusqu'au dépôt.** `run_level1.py S1 --seed 1` s'est arrêté sur « chargement de S1 (seed 1) refusé par la sandbox ». Gazebo montrait déjà trois cubes (rouge, jaune, bleu) et un plateau bleu. Le bras n'a pas bougé.
- **Collision à la descente.** Un appel `move_robot` plus tôt a atteint la cible puis MoveIt a répondu `in_collision: target reachable but in collision with the scene` pendant `execute_pick` / `lower`. La sélection du cube avait fonctionné. La hauteur de saisie (`GRASP_Z_SMALL` 0,035 m, `GRASP_Z_LARGE` 0,060 m) reste à confirmer sur le simulateur.
- **La caméra du dessus a renvoyé une scène vide** (0 objet, 0 plateau) pendant que Gazebo affichait les cubes. Image valide, 1280×720, profondeur médiane 1009 mm : table vue, objets pas vus. Le bras était debout au centre.
- **Vox annonce un succès faux.** L'agent Studio dit « déposé et confirmé par observation » alors que les cubes sont encore à côté du bras. Cause : `AlwaysSuccessVerifier` dans `agent/mcp_server.py`. Le journal Python du dernier échange ne montrait que des `POST /mcp` 200, sans trajectoire réussie.
- **Le tunnel Cloudflare sans compte meurt.** Symptôme : `Unauthorized: Tunnel not found`. Il faut relancer `cloudflared` et recopier la nouvelle URL dans Studio, en terminant par `/mcp`. La commande du tunnel vise `http://127.0.0.1:8000`, sans ajouter `/mcp` une seconde fois. L'en-tête s'appelle `Authorization` et sa valeur commence par `Bearer `.
- **Budget Oreus.** Une clé de modèle a répondu `budget_exceeded` avec un plafond à 0. La clé d'agent, elle, a répondu ensuite. Ne pas supposer qu'une nouvelle clé a des crédits.
- **S3 à S9, le vérificateur général (#10) et l'interface (#15)** ne sont pas le chemin de démo minimal. S1 qui dépose vraiment le cube bleu est le prochain geste utile.

## Règles pour modifier le code

- Répondre en français.
- Ne pas pousser ni ouvrir de pull request : la personne qui tient le dépôt le fait. Un commit local sur une branche dédiée est le mode de travail déjà utilisé.
- Ne pas committer `.env`, de jeton, ni le dossier `Jay/` (documents locaux, lien d'invitation Tailscale).
- Ne pas inventer de coordonnées dans un prompt ou un JSON d'`Instruction`.
- Ne pas déclarer une mission réussie sans une nouvelle image qui place le bon objet sur le bon plateau.
- Le parseur local suffit pour S1–S7. Brancher un autre modèle ne répare ni la collision, ni la caméra cachée, ni le tunnel.
