# Interface — console de l'agent

HTML, CSS et JS sans dépendance ni build. La page est `index.html` à la racine du dépôt (publiée telle quelle par GitHub Pages) ; ce dossier contient ses styles et scripts. Les données affichées sont factices (`mock.js`) tant que le backend n'est pas branché.

```bash
python3 -m http.server 8765   # depuis la racine du dépôt
```

Puis ouvrir http://127.0.0.1:8765.

Pour la démo avec le backend (macOS), une seule commande coupe les serveurs restés ouverts (ports 8765, 8791 et 8790), ouvre deux fenêtres Terminal (backend agent et page) puis la page dans le navigateur :

```bash
interface/lancer_demo.sh               # Oreus, puis Gemini en secours, puis agent déterministe
interface/lancer_demo.sh --sans-oreus  # Gemini (si configuré), puis agent déterministe
interface/lancer_demo.sh --sans-llm    # agent déterministe uniquement
```

Le lanceur lit `LLM_PROVIDERS`, `OREUS_*` et `GEMINI_*` dans `.env`.
Par défaut, la traduction JSON est essayée avec Oreus, puis avec Gemini,
puis effectuée par les règles locales. Le journal affiche le résultat de
chaque appel au modèle. Le chat montre le fournisseur, l'objectif compris
et sa justification. La page se connecte au backend via `window.AGENT_API_URL`
dans `config.local.js` (voir « Backend »).

Les messages du chat suivent les étapes du plan exécuté. Si la scène contient
des plateaux, le comptage attend la compréhension pour les omettre lors d’une
saisie seule. La prise est contrôlée avant la levée et sa confirmation est
annoncée au départ du transport. Seul le verdict final permet d’annoncer la
réussite. Une scène figée ne permet pas de confirmer le résultat visuellement.

Les commentaires sont indexés dans `/ui/state` et dans le journal JSONL actif.
Le curseur `messages_since` permet de recevoir plusieurs messages dans l’ordre
avant une éventuelle question. Ils restent hors de la mémoire du modèle.
Le test hors ligne du client se lance avec `node --test tests/test_messages_mission.mjs`.

## Organisation des modules

Les modules ES natifs nécessitent un serveur HTTP en local. Ouvrir directement la page en `file://` peut bloquer leur chargement.

- `app.js` initialise les composants, coordonne la remise à zéro et expose `window.AgentUI`. Les scripts de caméra et de dictée sont chargés ensuite dans cet ordre par `index.html`.
- `backend.js` lit l'état de l'agent, transmet les consignes et convertit le journal des outils. Le client est accessible dans la console avec `window.AgentBackend`.
- `components/` regroupe la conversation, le journal, la scène, le plan, les statuts, les articulations et le résultat. Chaque composant gère son propre état.
- `state.js` partage la scène détectée entre les composants. `utils.js` rassemble les libellés communs et les fonctions de formatage.
- `demo.js` charge `mock.js`, gère le choix du scénario et programme les étapes de la démo.

## Rejouer une démo

Choisir **S1**, **S3** ou **S9** dans le menu, puis cliquer sur **Rejouer une démo**. La démo utilise la consigne du scénario. Pour « Mission libre » et les scénarios sans démo, le menu bascule sur S3. Changer de scénario interrompt la lecture et efface le journal précédent.

- **S1 — Dépose le cube bleu sur le plateau bleu.** La vue du dessus affiche une simulation, même sans caméra connectée. Le contour foncé désigne le cube choisi. Il se déplace jusqu’au plateau en pointillés, puis la pince le libère. Le journal compare le plateau attendu au plateau observé et le bandeau confirme le dépôt.
- **S3 — Tri multi-objets.** L’agent range trois cubes par couleur. Après un échec MoveIt sur le cube rouge, il réessaie avec une approche plus haute.
- **S9 — Ambiguïté.** L’agent demande quel cube bleu déposer. Le menu et la démo sont grisés, le robot reste immobile et le journal reste vide. Survoler un choix pour repérer le cube dans la simulation. Cliquer sur une option pour la cocher en vert et remplir le champ, puis cliquer sur **Envoyer** ou appuyer sur **Entrée** dans le champ pour confirmer. Modifier le texte ou dicter une réponse décoche le choix. On peut aussi répondre directement dans le champ sans sélectionner de choix. La démo reconnaît aussi « premier » ou « 1 » pour la gauche et « deuxième », « second » ou « 2 » pour la droite. Si elle ne reconnaît aucun choix ou reconnaît les deux, elle redemande une précision sans lancer de commande. L’arrêt d’urgence annule la reprise, même si une réponse arrive ensuite.

Les commandes et les vérifications sont simulées, sans appel au robot. Les flux caméra sont indépendants de la démo et restent en arrière-plan pendant S1 et S9.

## Caméras

`cameras.js` affiche en direct la caméra du dessus, celle de la pince et la profondeur, à partir des routes de `robot/robot_api.py`. Il faut être sur le Tailscale de l'équipe.

- Adresse de la sandbox : copier `interface/config.example.js` en `interface/config.local.js` (ignoré par git) et y renseigner `window.SANDBOX_API_URL`. Sans ce fichier, la case « Direct » est désactivée et « Sandbox non configurée » s'affiche.
- Autre sandbox, ou sans fichier local (GitHub Pages) : `?sandbox=http://hote:port`, prioritaire sur le fichier.
- Cadence : `?cam_ms=500` (délai minimal entre deux images d'une même caméra)
- La pastille « Sandbox » de la barre du haut suit la réussite des images.
- Sur GitHub Pages (HTTPS), le navigateur bloque les images de la sandbox, qui est en HTTP. Sur le poste de démo, dans Chrome : cadenas → Paramètres du site → Contenu non sécurisé → Autoriser, puis recharger. En local (`http://127.0.0.1`), rien à faire.
- Cliquer sur une vignette pour la passer en vue principale. Le bouton plein écran agrandit tout le panneau. Chaque pastille indique l’état de sa vue (gris en attente, vert connecté, orange en pause, rouge déconnecté).

### Profondeur

La sandbox n'envoie pas d'en-tête CORS : la page peut afficher ses images, mais pas lire les octets du PNG 16 bits de `/image/top/depth`, et le navigateur le réduirait à 8 bits de toute façon. Le backend agent (`agent/ui_server.py`, voir « Backend ») le relaie tel quel sur `GET /ui/depth` avec les en-têtes CORS, puis `png16.js` décode les millimètres dans la page.

- La vue lit `/ui/depth` à l'adresse du backend (`window.AGENT_API_URL` ou `?agent=`). Sans adresse, elle affiche « Backend agent non branché ». Backend arrêté : la pastille de la vue passe au rouge, les autres caméras continuent.
- La profondeur passe par un client à part : elle reste visible pendant une mission et après un arrêt d'urgence.
- Depuis GitHub Pages, Chrome peut demander une fois l'autorisation d'accéder au réseau local : accepter.
- La légende suit les distances minimale et maximale de chaque image ; le zéro indique une mesure absente. Survoler la carte pour lire la distance.
- Sans backend, un autre code peut toujours fournir l'image avec `AgentUI.setDepth({ width, height, data })` (`Uint16Array` en millimètres, ligne par ligne), ou `AgentUI.setDepth(null)` pour revenir à l'attente.

## Dictée

`voice-recognition.js` branche le bouton micro sur la Web Speech API du navigateur : pas de clé ni de requête à écrire.

- Chrome ou Edge uniquement ; ailleurs, le bouton est désactivé.
- Il faut Internet (la transcription se fait chez Google) et HTTPS ou localhost.
- Un clic lance l'écoute, un second l'arrête ; elle s'arrête seule après une pause.
- Le texte remplit le champ sans l'envoyer : on relit, puis Entrée.
- Au premier clic, Chrome demande l'accès au micro : à accepter sur le poste de démo.

## Layout

Sur ordinateur, la conversation et le plan occupent la colonne gauche, les caméras restent au centre et le suivi du robot occupe la colonne droite. La liste des objets défile indépendamment des articulations.

| Zone | Contenu | Données (`agent/models.py`) |
|---|---|---|
| Barre du haut | Icône, mission, pastilles d'état (agent, robot, vision, sandbox, backend), scénario S1–S9, seed, chargement, démo, arrêt d'urgence | — |
| Gauche haut | Conversation (consigne, réponses, demandes de précision, micro) | `Instruction.clarification_needed` |
| Centre | Caméra du dessus avec détections, vignettes profondeur et pince, résultat de la mission en bandeau | `Scene` (pixels dans l'image du dessus, 1280×720), `MissionResult` |
| Gauche bas | Plan d'action : phase en cours, progression, étapes | `Plan.actions[].steps` |
| Droite bas | Journal : décision, commandes envoyées et leur résultat, vérification (voir ci-dessous) | événements `AgentUI.logEvent` |
| Droite haut | Hauteur de pince, articulations (animées d'une position à l'autre, en degrés) et scène détectée (objets et plateaux, positions en mètres) | `Scene` |

La hauteur affichée en centimètres vaut `(z + 0,02) × 100`, avec la table comme origine. Les démos utilisent les altitudes commandées et une hauteur de repos estimée à 24 cm. Sans altitude, la jauge disparaît et la valeur affiche « — ».

## Backend

Renseigner `window.AGENT_API_URL = "http://127.0.0.1:8791";` dans `interface/config.local.js` (ignoré par git, voir `interface/config.example.js`). Le paramètre `?agent=http://127.0.0.1:8791` est prioritaire. Sans adresse, la pastille affiche « Non branché », les démos S1, S3 et S9 restent disponibles et la conversation affiche « Backend agent non branché : consigne non envoyée. » après l'envoi d'une consigne.

Choisir un scénario pré-remplit la consigne. Pour charger le scénario dans la sandbox, cliquer sur **Charger**. La seed doit être un entier positif ou nul. Laisser le champ vide pour que le serveur tire la seed, ou utiliser `?seed=4` pour pré-remplir le champ. Après le chargement, la conversation et le champ indiquent la seed renvoyée par le serveur. Le chargement est indisponible sans backend, en « Mission libre », pendant une mission ou en attente d'une réponse.

| Route | Utilisation |
|---|---|
| `GET /ui/state?since=n` | Lit la mission, les pastilles, la scène, le plan, le résultat et les entrées de journal à partir de l'index `n`. |
| `POST /ui/mission` | Envoie une consigne `{ "phrase": "…" }`. |
| `POST /ui/answer` | Répond à la question de l'agent avec `{ "text": "…" }`. |
| `POST /ui/scenario/{id}` | Charge un scénario de S1 à S9, avec `{ "seed": 4 }` ou `{}` pour une seed tirée par le serveur. |
| `POST /ui/stop` | Demande l'arrêt d'urgence et attend `{ "stopped": true }`. |
| `GET /ui/depth` | Lit le PNG 16 bits de la caméra de profondeur (voir « Profondeur »). |

L'interface attend 500 ms entre deux lectures d'état et affiche le backend comme injoignable après trois échecs consécutifs. Au rechargement de la page, elle relit le journal depuis le début. Une nouvelle mission réelle interrompt la démo et remet à zéro les panneaux de suivi en conservant la conversation.

**Arrêt d'urgence** arrête la démo, annule la demande de précision locale et demande aussi l'arrêt au backend si son adresse est configurée. La conversation indique « Arrêt confirmé par le backend. » si la sandbox confirme, ou « Arrêt NON confirmé par le backend » avec le motif de l'échec.

### API de l'interface

Le client met à jour les composants via `window.AgentUI` (`app.js`) :

```js
AgentUI.addMessage("agent", "texte", "question")   // variantes : progress | question | error
AgentUI.logEvent(event)                            // journal, voir « Journal structuré »
AgentUI.setPhase("plan")                           // understand, perceive, plan, execute, verify, done
AgentUI.setScene(scene)                            // Scene
AgentUI.setPlan(plan)                              // Plan
AgentUI.setActiveAction(0, "grasp_object")
AgentUI.completeAction(0)
AgentUI.setSystem({ agent: "executing", robot: "moving", vision: "ready" })
AgentUI.setConnection("backend", "ok")             // ok | error | unknown | off
AgentUI.setJoints(joints, z)                       // articulations en radians, altitude optionnelle en mètres (base_link)
AgentUI.setResult(missionResult)                   // MissionResult
AgentUI.setCamera("top", url)                     // déjà alimenté par cameras.js
```

### Demande de précision

```js
AgentUI.awaitClarification("Quel cube dois-je déplacer ?", (reponse) => {
  // Traiter la réponse dans la démo.
}, [
  { label: "Le cube de gauche", object_id: "cube_blue_1" },
  { label: "Le cube de droite", object_id: "cube_blue_2" },
])
```

`awaitClarification(question, onAnswer, options)` interrompt les étapes simulées programmées, affiche la question dans la conversation et le bandeau (`clarification_needed`), passe l’agent en `waiting_user` et place le curseur dans le champ de réponse. Le menu et la démo restent bloqués. L’arrêt d’urgence reste accessible.

Le tableau `options` est facultatif. Sans choix, la saisie reste libre. Chaque choix fournit un `label` à insérer dans le champ et, éventuellement, un `object_id` à surligner au survol ou au focus clavier. Les choix apparaissent au-dessus du champ de saisie, tandis que la question reste dans la conversation. La sélection seule ne déclenche aucun rappel. Les choix disparaissent à la résolution de la question.

En démo, l’envoi d’une réponse non vide appelle `AgentUI.resolveClarification()`, puis le rappel facultatif `onAnswer` avec le texte sans espaces de début ni de fin. Un appel direct à `resolveClarification()` retire le bandeau et débloque les commandes sans lancer le rappel.

Avec le backend, la question s'affiche une seule fois par demande, avec une réponse libre. Après l'envoi, l'interface attend le nouvel état de la mission. En cas d'erreur d'envoi, la réponse peut être corrigée et renvoyée.

## Journal structuré

Le panneau « Journal » montre les observations et les appels d'outils, ainsi que les décisions, commandes et vérifications des démos. Il reçoit des événements structurés via `AgentUI.logEvent(event)`. L'interface construit le texte affiché à partir des champs (identifiants de la scène, nombres, codes) et échappe les valeurs externes (exigence de l'issue #15).

Événements pris en charge :

```js
// Décision : quel objet va où, et pourquoi.
{ type: "plan", action: 0, object_id: "cube_blue_1", destination_id: "platform_blue",
  reason: "same_color", attempt: 1 }

// Commande envoyée : outil du client robot et ses arguments.
{ type: "command", id: "cmd_1", action: 0, step: "approach_object",
  tool: "move_pose", args: { x: 0.21, y: 0.08, z: 0.12 } }
{ type: "command", id: "cmd_2", action: 0, step: "open_gripper",
  tool: "move_gripper", args: { gripper: 60 } }
{ type: "command", id: "cmd_29", tool: "move_joints",
  args: { shoulder_pan: 0, shoulder_lift: -57, elbow_flex: 80, wrist_flex: 34 } }

// Résultat d'une commande : success, ou error_message (tel que remonté par la sandbox).
{ type: "command_result", command_id: "cmd_1", success: true }
{ type: "command_result", command_id: "cmd_1", success: false,
  error_message: "MoveIt: no motion plan found" }

// Vérification : attendu, observé, ok / ko.
{ type: "verification", action: 0, check: "object_on_platform", object_id: "cube_blue_1",
  expected: "platform_blue", observed: "platform_blue", ok: true }
{ type: "verification", check: "cubes_sorted", expected: 3, observed: 3, ok: true }
{ type: "verification", check: "mission_result", ok: false, error_message: "aucun verdict" }

// Observation : ligne neutre, avec un libellé choisi dans l'interface.
{ type: "observation", tool: "observe_scene" }
```

| Champ | Rôle |
|---|---|
| `action` | Index de l'action dans `Plan.actions` (optionnel). Affiché « action 1, 2… ». |
| `object_id`, `destination_id` | Identifiants de la `Scene`, affichés « cube petit bleu », « plateau bleu ». |
| `reason`, `check` | Codes traduits par `REASON_FR` et `CHECK_FR` (`components/journal.js`) ; un code inconnu s'affiche tel quel. |
| `step` | Étape de `PICK_AND_PLACE_STEPS`, traduite par `STEP_FR`. |
| `tool`, `args` | Pour les démos, `move_pose` (x, y, z en mètres), `move_joints` (degrés) et `move_gripper` (`gripper` en degrés). Le backend fournit `move_robot` avec ses arguments et `control_gripper` affiché comme `move_gripper(state=…)`. Les observations utilisent `observe_scene`, `detect_objects` ou `unknown`. |
| `id`, `command_id` | Lient un résultat à sa commande. Sans `command_id`, le résultat va à la dernière commande en attente. |
| `expected`, `observed` | Identifiant de la scène, nombre, texte ou petit objet `{ clé: valeur }`. |

Rendu : une commande s'affiche en attente (point bleu), puis passe à ✓ quand son résultat arrive, ou à ✕ avec l'`error_message`. En tête du panneau, un compteur indique le nombre de commandes et d'échecs. Les trois démos (`MOCK.DEMO(ui, scenarioId, playDemo)`) utilisent `AgentUI.logEvent`. S1 émet une décision, 10 commandes avec leurs résultats (retour au repos compris) et une vérification `object_on_platform`. S3 inclut un échec MoveIt suivi d'une reprise. En S9, le rappel `playDemo` programme la même séquence que S1 pour le cube choisi après la réponse (décision `clarification`).

Les entrées `ToolLog` du backend sont consommées dans l'ordre de leur index. `verify_result` devient une vérification `mission_result`. `ask_clarification` s'affiche dans la conversation. Si l'index `next` renvoyé est inférieur à l'index demandé, l'interface vide le journal et reprend la lecture à zéro.
