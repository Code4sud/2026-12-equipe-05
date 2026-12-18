# Passation LLM — branche `test/10+15` (état au 2026-12-17, ~22 h 45)

Ce fichier donne le contexte pour reprendre le travail. Le dépôt, le code et les textes sont en français : reste en français.

## Nature de la branche

- **Branche d'intégration expérimentale**, poussée sur `origin/test/10+15` (HEAD `e2d5601`). Ne pousse jamais sur `main`.
- Elle part de deux PR **encore ouvertes**, fusionnées sans attendre leur validation :
  - **PR #25** `feat/15-interface` : interface web et serveur de démo ;
  - **PR #29** `feat/10-verification-resultat` : vérification du résultat et correction après échec (#10).
- `origin/main` (jusqu'à la PR #30, `8e3930e`) est entièrement incluse.
- La branche a été créée à `9abd0c3`, juste après le merge `23de930` de #10 dans #15. Ses commits propres vont de `9abd0c3` à `HEAD` : 37 commits, 65 fichiers, +4 642/−1 946 lignes (la suppression de la démo compte pour ~1 000 lignes).
- Cinq branches expérimentales `t3/*` y ont été fusionnées (worktrees dans `~/.t3/worktrees/2026-12-equipe-05/`).
- Tests : `.venv/bin/python -m pytest -q` (377 passent à `e2d5601`) et `node --test tests/test_messages_mission.mjs` (2 tests, client JS de l'interface).

## Méthode clé : optimiser un scénario jusqu'à 3/3

C'est le point le plus utile de la branche. Le prompt prêt à l'emploi est `docs/passation/prompt-optimisation-scenario.md` (paramètres `{SCENARIO}`, `{SEEDS}`, `{MODE}`, `{BUDGET}`, `{NON_REGRESSION}`).

- **Boucle** : mesure de départ (`banc.py` sur 3 seeds, photos lues) → classement des échecs (compréhension, perception, plan, geste, sandbox) → une hypothèse chiffrée → le plus petit essai qui la teste (`survol.py`, puis `banc.py --saisie-seule`, puis mission complète) → un seul changement, gardé seulement si la mesure s'améliore → `pytest` → commit avec la mesure → journal `logs/banc/<date>_optimisation_<S>/iterations.md`.
- **Validation** : 3/3 sur les mêmes seeds avec le même SHA, et pas de régression sur S1.
- **Interdits** : reset pour masquer une prise ratée, seed de remplacement, consigne réécrite, limite de sécurité relâchée sans le dire, deux scripts sur le robot en même temps.
- **Exemple réel** : S1, section E ci-dessous (5 commits, de `91cc806` à `0d9686f`).
- **Variante mesure seule** : `docs/passation/prompt-campagne-S2-S9.md`, sans modification du code ni rejeu. Rapport : `docs/passation/campagne-S2-S9.md`.
- **Limite actuelle du banc** : la CLI rejoue une seed après un reset de la sandbox et ne gère pas le dialogue de S9. La campagne a donc appelé `scripts.banc._tentative` (privée) et un pilote S9 écrit à la main. Ajouter `--sans-reprise` et `--reponse "…"` à `banc.py` rendrait la méthode utilisable sans bricolage.

## Fichiers utiles

Le dossier `docs/passation/` est versionné ; `logs/` ne l'est pas (photos, journaux et rapports restent sur le poste qui a lancé les essais).

- **Passation** : `resume-equipe.md`, `resume-llm.md` (ce fichier), `audit-branche.md`.
- **Prompts** : `prompt-optimisation-scenario.md` (boucle jusqu'à 3/3), `prompt-campagne-S2-S9.md` (mesure seule).
- **Résultats de référence** : `rapport-S1.md`, `campagne-S2-S9.md`, et `pilote-campagne-S2-S9.py` (pilote écrit par l'agent, dialogue S9 compris).
- **Essais automatiques** : `scripts/banc.py`, `scripts/survol.py`, `scripts/essais.py` (verrou, déblocage, captures), `vision/mesures.py`, `tests/test_banc.py`.
- **Calibration** : `scripts/calibrate.py` (`capture` envoie le bras sur une grille et enregistre les images ; le pixel du doigt se relève à la main dans `points.json` ; `fit` recalcule), `vision/calibration.py`, `config/calibration.json` (en service), `tests/fixtures/calibration/` (`doigt.json`, `points.json`, images), `tests/test_calibration.py`, `tests/test_calibrate_script.py`.

## Projet (rappel)

- Agent qui pilote un bras SO-101 simulé dans Gazebo, par une API HTTP (`BASE_URL` dans `config/settings.py`, client `robot/robot_api.py::SandboxClient`).
- Chaîne d'une mission :
  1. vision (`vision/vision.py`, `vision/calibration.py`, `config/calibration.json`) ;
  2. compréhension (`agent/llm.py` traducteur JSON, ou règles locales `agent/nlp_parser.py::parse_french`) ;
  3. plan (`agent/planner.py`) ;
  4. exécution (`robot/robot_controller.py`, `robot/kinematics.py`) ;
  5. vérification (`verification/verifier.py`).
- Orchestration : `agent/agent.py::Agent.process_instruction`.
- Démo : `agent/ui_server.py` (port 8791) et l'interface (port 8765), lancées par `./interface/lancer_demo.sh`. Seul ce script lit `.env`.
- Interface : `index.html` à la racine, modules dans `interface/` (`app.js`, `backend.js`, `scenarios.js`, `components/`). Doc : `interface/README.md`.
- Scénarios : `pdf-recap.md`. Consignes du banc : `scripts/banc.py::CONSIGNES`.

## Travail de la branche, par thème (commits dans l'ordre)

### A. Vérification #10 et interface (17/12, après-midi)

- `9abd0c3` : garder la scène affichée pendant un mouvement, après le merge de #10.
- `3466a24` : brancher `SceneVerifier` et `GraspChecker` dans `ui_server`.
- `6724523` : afficher `clear_view` et la raison d'un échec de vérification.
- `6a8df90` : masquer le bandeau de résultat au clic.
- `b099de4` : chargement de scénario accepté sans champ `success` ; délais plus longs pour Charger et l'arrêt.
- `2ed5005` : `/ui/state` publie `mission.loading`, et l'interface bloque l'envoi, le menu, Démo et Charger pendant une mission ou un chargement (l'arrêt reste possible). `load_scenario` attend que le bras soit posé : la sandbox l'annonce « moving » pendant ~6 s après un chargement. Le 502 de chargement donne sa cause.
- `3089104`, merge de `t3/journal-robot-chat` : journal en direct, pose du bras et messages du modèle dans le chat.
- `20909ab` : bouton Recharger (scénario et seed actuels du backend).

### B. LLM traducteur déterministe

- `d102cea`, merge de `t3/deterministic-llm-translation` (`f2e7b55`) : le LLM ne produit qu'un objectif JSON, validé avant tout pilotage. La suite est du Python déterministe, quel que soit le fournisseur. Oreus d'abord, Gemini en secours (`af9be27`, issu de #15).
- `a90b316` : le modèle annonce une phrase avant chaque appel d'outil.
- `b027c0d` : une réponse sans JSON compte comme une panne passagère ; même demande renvoyée, jusqu'à 3 essais par fournisseur.

### C. Portée et robustesse du bras

- `1c97ccf`, merge de `t3/limit-top-grasp-reach` : limite de portée des saisies et des dépôts.
- `3e58fdf`, puis `410c99d` : rayon porté à 35 cm, puis 40 cm (`TOP_DOWN_MAX_RADIUS_M`=0,40). À 35 cm, plus de la moitié des seeds étaient refusées.
- `b7f2782` : `GRIPPER_OPEN_TOLERANCE`=6° (une pince à 58° pour une cible de 60° comptait comme figée) ; `ensure_ready` attend jusqu'à `SANDBOX_READY_TIMEOUT`=15 s au lieu de refuser.

### D. Journaux et saisie par cinématique inverse

- `3dbf727`, merge de `t3/persist-mission-logs` : `logs/missions/*.jsonl` et synthèse dans `logs/missions.jsonl`.
- `c5d1411`, merge de `t3/so101-vertical-grasp-kinematics` (`b32552e`) : `GRASP_MODE=joints` par défaut. La pince est quasi verticale, la cible est le milieu des mâchoires, et la cinématique inverse (`robot/kinematics.py`) est validée à <0,1 mm contre `/kinematics/forward`.
- `1e1f551` : `APPROACH_Z`=0,08 (au lieu de 0,12) et `GRASP_MAX_TILT_DEG`=45 (au lieu de 35). Le trajet vertical atteint 18 à 41 cm, au lieu de 25 à 32 cm.

### E. Réglage de la saisie sur S1 (17/12, soirée)

- `7fc3c0f` : vision, face supérieure à 80 % de la luminosité max ; un cube à l'ombre d'un montant n'est plus jugé caché.
- `91cc806` : `SANDBOX_WAIT=tolerance` (articulations à 1,5° de `final_joints_deg`, pince à sa cible, assez ouverte ou bloquée) ; `GRASP_STEP_M`=0,06 (descente de 4,5 cm en un `move_joints`, écart ≤1,4 mm) ; pas de réouverture d'une pince déjà ouverte, ni de second repli.
- `121bbdb` : recalibration de la caméra du dessus sur le doigt fixe, poses jusqu'à x=0,404 m et \|y\|=0,301 m.
- `18bafa8` : `OPEN_JAW_OFFSET_M`=−0,022.
- `ca35712` : `GRASP_Z_SMALL`=−0,010 en mode joints (avant : +0,035).
- `0d9686f` : le planner avance la cible le long de l'axe des doigts inclinés (~7,1 mm), petits cubes seulement.
- `804d749` : `scripts/banc.py`, `scripts/survol.py`, `scripts/essais.py` (verrou `exclusivite`, `debloquer`, captures), `vision/mesures.py`.
- `6ebf68a` : le banc conserve la cause initiale d'un blocage, fait un reset et rejoue la seed une fois.

Chaque réglage est documenté dans `README.md`, avec sa mesure.

### F. Messages de mission et nettoyage de l'interface (17/12, fin de soirée)

- `85ffde2` (ancienne branche `feat/messages-mission`) : `agent/messages_mission.py` raconte chaque `robot_step` dans le chat jusqu'au verdict final ; `/ui/state` expose `messages` et `messages_next`.
- `37c5d01` : suppression du bouton « Rejouer une démo » et de `mock.js`. `demo.js` devient `scenarios.js` (menu S1–S9, seed, Charger/Recharger, blocage des commandes). Le backend JS n'a plus de mode « démo affichée ».
- `c63ac56` : code mort retiré (mode simulation de la vision, surbrillance, choix cliquables du chat, événements `plan` du journal, libellés jamais émis, CSS associé, `interface/palettes.html`, port 8790 de l'ancien relais dans `lancer_demo.sh`). `awaitClarification(question, onAnswer)` attend toujours l'accord du backend.
- `a82358e` : bloc « attendu / observé » retiré du journal (`verify_result` ne renvoie ni `expected` ni `observed`).
- `7e70c51` : `interface/README.md` aligné sur ce que le backend émet réellement.
- `e3c1b8c` : stepper du plan, traits sous les bulles et verts entre deux étapes terminées.
- `e2d5601` : plan d'action dans l'ordre réel (perceive → understand → plan → execute → verify). `backend.js::afficherPhase` déduit les phases du journal (`observe_scene` → understand, `appel_llm` sans erreur → plan), sans retour en arrière sauf l'exécution d'une reprise. `plan.js::PLAN_STEP` traduit le geste du contrôleur (`approach`, `lower`… en phase `pick`/`place`) en étape de `PlanAction.steps` pour le sous-titre « descente · 6/8 ». Sans LLM, rien ne marque la fin de la compréhension : elle reste affichée jusqu'au premier mouvement.

## Réglages actuels (`config/settings.py`, surchargeables par variable d'environnement)

- `APPROACH_Z`=0,08 · `GRASP_Z_SMALL`=−0,010 · **`GRASP_Z_LARGE`=0,060 (non réglé)** · `PLACE_Z`=0,045.
- `GRIPPER_OPEN`=30° · `GRIPPER_GRASP`=0° · `GRIPPER_OPEN_TOLERANCE`=6°.
- `OPEN_JAW_OFFSET_M`=−0,022 · `GRASP_MAX_TILT_DEG`=45 · `GRASP_STEP_M`=0,06 · `TOP_DOWN_MAX_RADIUS_M`=0,40.
- `SANDBOX_WAIT=tolerance` ; `idle` = ancien comportement.

## Mesures (S1)

- Survols initiaux : écart pince-cube de 31 à 53 mm. Après recalibration et correction des mâchoires : 4 à 11 mm.
- À −10 mm, la seed 1 glissait encore. Avec la compensation de 7,1 mm, la prise tient (pince bloquée à ~17,5°, contre ~1,4° à vide).
- Seeds 1, 2 et 3 réussies (2 après reset). Durée hors chargement : 186,4 / 182,5 / 186,8 s, soit 185,2 s en moyenne (contre 275 s avant). Écart à l'approche : 7,5 à 8,5 mm.
- Répartition moyenne : approche 23 s, descente et remontée 55 s, pince 13 s, transport et dépôt 46 s, repli et dégagement 38 s.
- Avec LLM : S1 seed 2439 réussie depuis la démo. Gemini a interprété la consigne après trois échecs d'Oreus.
- Détails : `docs/passation/rapport-S1.md` (le bilan JSON et les photos restent en local dans `logs/banc/`).

## Pièges

- **Le serveur de démo ne recharge pas le code Python.** Redémarre-le avec `./interface/lancer_demo.sh` après une modification. Le JS et le CSS de l'interface sont relus à chaque rechargement de page.
- **Il n'y a plus de démo hors ligne dans l'interface.** Sans backend (GitHub Pages), seules les caméras s'affichent.
- **Une seule sandbox, un seul robot.** Ne lance jamais deux scripts en même temps. Avant de piloter, vérifie que `GET http://127.0.0.1:8791/ui/state` renvoie `mission.running` à false.
- **Bras coincé** (`START_STATE_INVALID`, 500 répétés sur `/state/robot`, timeouts de 90 s sur `/move/*`) : `POST /sandbox/reset`, puis recharger le scénario.
- **Aucune clé** dans le code ni dans les journaux. `logs/` est gitignoré.
- **Ne change pas une valeur par défaut sans la mesurer.**
- **`scripts/survol.py` ne lit aucun argument** : `survol.py --help` lance un vrai survol et fait bouger le bras.
- **Avant de fusionner dans `main`** : #25 et #29 sont encore ouvertes. Cette branche contient leur code, donc les fusionner d'abord, puis rebaser ou fusionner, pour éviter des conflits.

## Pistes ouvertes

- **Grands cubes (35 mm)** : régler `GRASP_Z_LARGE` et étendre la compensation d'inclinaison (`survol.py`, puis `banc.py --saisie-seule`).
- **Vitesse** : gain estimé à 2 min – 2 min 30 par mission. Fusionner le repli et le dégagement de la caméra ; mesurer les attentes client et MoveIt. Une descente et une remontée en un seul mouvement font dévier la pince jusqu'à 7,4 mm : risqué.
- **Compréhension** : `parse_french` échoue sur les homophones de dictée (« cul » pour « cube »), sur « mets le bleu sur… », sur les négations et sur les corrections. Un JSON LLM valide mais contraire à la phrase passe les validations.
- **Plan d'action** (`e2d5601`) : testé hors ligne (test node et rendu Chrome), pas encore observé pendant une vraie mission. À vérifier sur S1 et S3, avec et sans LLM.
- **Campagne S2 à S9** : rapport séparé. Rapport : `docs/passation/campagne-S2-S9.md` ; photos et journaux en local dans `logs/banc/2026-12-17_213335_campagne_S2-S9/` (non versionné).

## Commandes

```bash
.venv/bin/python scripts/survol.py
.venv/bin/python scripts/banc.py --scenario S1 --seeds 1 2 3 --sans-llm --saisie-seule
.venv/bin/python scripts/banc.py --scenario S1 --seeds 1 2 3 --sans-llm
```

Les sorties vont dans `logs/banc/<date>_<scénario>_seed<n>/` : photos à l'approche, à la fermeture, après la levée et à la fin, plus un rapport JSON.
