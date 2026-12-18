# Audit du code · branche `test/10+15` (17/12)

## Périmètre

- **Code relu :** le travail propre à la branche, `23de930..6ebf68a`, soit 45 fichiers et +3 885 / −770 lignes.
  - `23de930` contient déjà les PR #25 et #29, ainsi que `main` à jour. Leur code n'est pas audité ici.
  - L'interface web (`interface/`, `index.html`) est exclue.
- **Méthode :** relecture des modules suivants, recoupée avec les journaux de la campagne S2–S9 :
  - `robot/robot_api.py`, `robot/robot_controller.py`, `robot/kinematics.py` ;
  - `agent/planner.py`, `agent/agent.py`, `agent/llm.py`, `agent/oreus.py`, `agent/nlp_parser.py` ;
  - `agent/ui_server.py`, `agent/journal_mission.py` ;
  - `scripts/banc.py`, `scripts/essais.py`, `scripts/survol.py` ;
  - `vision/calibration.py`, `vision/mesures.py`, `config/settings.py`.
- **Tests :** les 368 tests passent. Aucun test n'a été ajouté pendant l'audit, et rien n'a été modifié.

---

## En bref

- 🔴 **1 problème important :** la hauteur de saisie des grands cubes.
  - Un second soupçon, le rejeu d'un plan périmé, a été écarté après reproduction hors ligne.
- 🟠 **3 points à surveiller :** robustesse et messages trompeurs.
- ⚪ **5 remarques mineures.**
- ✅ **Bon niveau général :**
  - réglages validés au démarrage ;
  - aucun secret dans le code ;
  - route des journaux protégée ;
  - verrou d'exclusivité sur la sandbox ;
  - tests nombreux.

---

## 🔴 Importants

### 1. Les grands cubes sont saisis 45 mm trop haut

- **Où :** `config/settings.py:134`
- **Constat :** `GRASP_Z_SMALL` a reçu une valeur propre au mode `joints` (−10 mm), mais pas `GRASP_Z_LARGE`, qui vaut toujours 60 mm.
  - Cette valeur visait le point piloté de l'ancien mode `pose`, environ 11 cm en arrière des mâchoires.
  - En mode `joints`, la cible est le milieu des mâchoires. Avec une table à −20 mm, le dessus d'un grand cube (35 mm) est à +15 mm : les doigts se ferment 45 mm au-dessus.
- **Ce que ça casse :**
  - S2 a échoué 3 fois sur 3 avec « la pince a atteint sa consigne de fermeture » sur le grand cube jaune ;
  - S9 seeds 1 et 3 ont échoué de la même façon sur le grand cube rouge.
- **La compensation d'inclinaison ne s'applique pas non plus aux grands cubes**, car elle est limitée à `size == "small"` (`agent/planner.py:389`).
- **Correction :**
  - donner à `GRASP_Z_LARGE` une valeur propre au mode `joints`, autour de 0 mm, à mesurer avec `survol.py`, puis `banc.py --saisie-seule` sur S2 ;
  - étendre la compensation d'inclinaison aux grands cubes.

### ~~2. Un ancien plan rejoué quand le replan échoue~~ : écarté après vérification

- **Soupçon :** si `replan` échoue (« cube en partie caché »), `self.plan` garde le plan précédent, et `_resolve_plan` le réutiliserait.
- **Vérifié hors ligne, c'est faux.** `_observe_scene` vide `self._plans` à chaque observation (`agent/agent.py:327`).
  - `_resolve_plan` ne réutilise `self.plan` que si son identifiant est encore dans ce cache. Il ne l'est plus après une observation.
  - Le plan est donc recalculé sur la nouvelle scène, et le cube caché est refusé sans aucun mouvement.
- **Reste un détail de lisibilité :** `self.plan` pointe vers un plan qui n'est plus valable. Le remettre à `None` dans le `except` rendrait l'intention explicite, sans changer le comportement.

---

## 🟠 À surveiller

### 3. « Hors de portée » s'affiche aussi pour un cube trop proche de la base

- **Où :** `robot/kinematics.py` (`_solve_path`) et `agent/planner.py` (`_check_reach`).
- **Constat :** campagne S6 seed 2 et S7 seed 3, refusées à (0,151 ; 0,106) m et (0,163 ; 0,090) m, soit à environ 18 cm de la base.
  - La limite vient d'en bas : avec l'approche à 8 cm et 45° d'inclinaison au maximum, la zone accessible commence vers 18 cm.
  - Le message dit « hors de portée », ce qui laisse penser que le cube est trop loin.
- **Correction :**
  - distinguer « trop proche » et « trop loin » dans le message ;
  - documenter la portée minimale ;
  - envisager une approche plus basse, ou une inclinaison plus forte, près de la base.

### 4. En mode `tolerance`, on n'attend plus que le bras soit libre avant un ordre

- **Où :** `robot/robot_api.py:161-164`
- **Constat :** avec `SANDBOX_WAIT=tolerance` (le défaut), `ensure_ready` ne vérifie que la connexion et rend la main aussitôt.
  - `READY_TIMEOUT` (15 s) ne sert donc qu'en mode `idle`. Le commit `b7f2782` l'avait pourtant ajouté pour ce cas.
  - Après un arrêt d'urgence, ou un mouvement arrêté par MoveIt, l'ordre suivant part immédiatement.
  - C'est cohérent avec la mesure (la sandbox accepte l'ordre pendant la convergence), mais c'est un risque de `START_STATE_INVALID`.
- **Correction :** en mode `tolerance`, attendre quand même quand l'état affiche `planning` ou `executing`, sans attendre `moving`.

### 5. `_wait_joints` peut rendre la main trop tôt

- **Où :** `robot/robot_api.py:206-214`
- **Constat :**
  - une articulation absente de l'état publié est considérée comme atteinte (`joints.get(k, v)`) ;
  - au bout de `SETTLE_TIMEOUT` (4 s), la fonction rend la main sans erreur, même si l'état n'a pas convergé.
- **Effet :** c'est sans conséquence tant que MoveIt confirme `final_joints_deg`. Si l'état publié reste bloqué, rien ne le signale.
- **Correction :** journaliser un avertissement quand le délai expire.

---

## ⚪ Mineurs

- **Le banc et le survol exigent que la démo tourne** (`scripts/essais.py:17` et `:57`).
  - Chaque POST interroge `127.0.0.1:8791`. Si la démo est arrêtée, `requests` lève une `ConnectionError`, qui n'est pas une `SandboxError`.
  - L'erreur sort donc sans arrêt d'urgence. Ce n'est pas grave avant un ordre, mais c'est surprenant.
  - Correction : tolérer l'absence de démo, ou convertir l'erreur.
- **Le chargement de scénario est journalisé même quand il est refusé** (`agent/ui_server.py`, `charger_scenario`).
  - L'événement est écrit avant `_reserver_robot()`, donc aussi pour un 409.
- **Une réponse de clarification incomprise repose la même question.**
  - Dans `_AgentInterface._read_consigne`, si les règles locales ne comprennent pas la réponse, l'agent reprend la consigne en attente, qui contient encore `clarification_needed`.
  - En mode sans LLM, l'utilisateur peut tourner en boucle.
- **Une prise ratée deux fois arrête la mission sans replanification** (`GraspError` dans `process_instruction`).
  - C'est un choix défendable, après deux fermetures sur place, mais `max_attempts` ne s'applique pas à ce cas.
  - À documenter.
- **CORS :** `https://code4sud.github.io` est une origine autorisée, donc toute page de ce domaine peut piloter le robot local depuis le navigateur.
  - C'est voulu pour la page GitHub Pages. À garder en tête si d'autres pages sont publiées dessus.

---

## ✅ Ce qui est solide

- **Réglages validés au démarrage**, avec des valeurs finies, des intervalles et des modes connus.
- **Cinématique inverse :**
  - testée contre `/kinematics/forward` ;
  - même branche et même inclinaison sur tout le trajet, donc pas de saut de posture.
- **LLM bien cadré :**
  - JSON validé par Pydantic (`extra="forbid"`) ;
  - le modèle ne voit ni les positions ni les identifiants ;
  - une correction au maximum, puis le fournisseur suivant.
- **Journaux :**
  - identifiant de la route `/ui/log/{id}` contrôlé par une regex, donc pas de traversée de chemin ;
  - le banc n'enregistre pas les réponses brutes des fournisseurs.
- **Aucun secret** dans le diff. Les clés ne sont lues que dans l'environnement.
- **Exclusivité de la sandbox** par `flock`. Le banc conserve la cause initiale d'un blocage et ne rejoue qu'une fois.

---

## Addendum · interface (17/12, ~22 h 45)

L'interface était exclue de l'audit ci-dessus. Elle a depuis été relue à part, et nettoyée sur la branche (`37c5d01` à `e2d5601`) :

- **Démo scénarisée supprimée** : bouton « Rejouer une démo », `mock.js` et tout ce qui n'était appelé que par elle (mode simulation de la vision, surbrillance, choix cliquables du chat, événements de journal que le backend n'émet pas, `palettes.html`). Environ 1 000 lignes en moins.
- **Deux bugs corrigés dans le plan d'action** :
  - le sous-titre « étape x/n » ne s'affichait jamais, car le plan et le contrôleur ne nomment pas les étapes pareil ;
  - « Observer la scène » et « Planifier » ne passaient jamais par « en cours », et le stepper n'était pas dans l'ordre réel (le backend observe avant de lire la consigne).
- **Vérifié** : `node --check` sur tous les modules, imports et exports cohérents, 2 tests node, page chargée dans Chrome headless sur le vrai backend sans erreur JS. **Non vérifié** : les clics (consigne, précision, arrêt) pendant une vraie mission.

## Ordre de correction conseillé

1. **`GRASP_Z_LARGE` en mode `joints`**, et la compensation pour les grands cubes. C'est ce qui débloque S2 et une partie de S9.
2. **Message « trop proche » ou « trop loin »**, et documentation de la portée minimale.
3. Les autres points, si le temps le permet.
