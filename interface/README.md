# Interface — console de l'agent

HTML, CSS et JS sans dépendance ni build. La page est `index.html` à la racine du dépôt (publiée telle quelle par GitHub Pages) ; ce dossier contient ses styles et scripts. Les données affichées sont factices (`mock.js`) tant que le backend n'est pas branché.

```bash
python3 -m http.server 8765   # depuis la racine du dépôt
```

Puis ouvrir http://127.0.0.1:8765.

## Organisation des modules

Les modules ES natifs nécessitent un serveur HTTP en local. Ouvrir directement la page en `file://` peut bloquer leur chargement.

- `app.js` initialise les composants, coordonne la remise à zéro et expose `window.AgentUI`. Les scripts de caméra et de dictée sont chargés ensuite dans cet ordre par `index.html`.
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

La sandbox n'envoie pas d'en-tête CORS : la page peut afficher ses images, mais pas lire les octets du PNG 16 bits de `/image/top/depth`, et le navigateur le réduirait à 8 bits de toute façon. Un relais local ajoute les en-têtes, puis `png16.js` décode les millimètres dans la page.

```bash
python3 interface/depth_proxy.py   # depuis la racine du dépôt, bibliothèque standard seulement
```

- Le relais lit l'adresse de la sandbox dans `config.local.js` (ou `--sandbox http://hote:port`, ou `$SANDBOX_API_URL`). Il écoute sur `http://127.0.0.1:8790` (`--port` pour changer) et ne relaie que `/image/top/depth`.
- Côté page : `window.DEPTH_PROXY_URL` dans `config.local.js`, ou `?depth_proxy=http://127.0.0.1:8790`, prioritaire. Sans adresse, la vue affiche « Relais profondeur non configuré ». Relais arrêté : la pastille de la vue passe au rouge, les autres caméras continuent.
- Depuis GitHub Pages, Chrome peut demander une fois l'autorisation d'accéder au réseau local : accepter.
- La légende suit les distances minimale et maximale de chaque image ; le zéro indique une mesure absente. Survoler la carte pour lire la distance.
- Sans relais, un autre code peut toujours fournir l'image avec `AgentUI.setDepth({ width, height, data })` (`Uint16Array` en millimètres, ligne par ligne), ou `AgentUI.setDepth(null)` pour revenir à l'attente.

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
| Barre du haut | Icône, mission, pastilles d'état (agent, robot, vision, sandbox), scénario S1–S9, démo, arrêt d'urgence | — |
| Gauche haut | Conversation (consigne, réponses, demandes de précision, micro) | `Instruction.clarification_needed` |
| Centre | Caméra du dessus avec détections, vignettes profondeur et pince, résultat de la mission en bandeau | `Scene` (pixels dans l'image du dessus, 1280×720), `MissionResult` |
| Gauche bas | Plan d'action : phase en cours, progression, étapes | `Plan.actions[].steps` |
| Droite bas | Journal : décision, commandes envoyées et leur résultat, vérification (voir ci-dessous) | événements `AgentUI.logEvent` |
| Droite haut | Hauteur de pince, articulations (animées d'une position à l'autre, en degrés) et scène détectée (objets et plateaux, positions en mètres) | `Scene` |

La hauteur affichée en centimètres vaut `(z + 0,02) × 100`, avec la table comme origine. Les démos utilisent les altitudes commandées et une hauteur de repos estimée à 24 cm. Sans altitude, la jauge disparaît et la valeur affiche « — ».

## Brancher le backend

Tout passe par `window.AgentUI` (`app.js`) :

```js
AgentUI.addMessage("agent", "texte", "question")   // variantes : progress | question | error
AgentUI.logEvent(event)                            // journal, voir « Journal structuré »
AgentUI.setPhase("plan")                           // understand, perceive, plan, execute, verify, done
AgentUI.setScene(scene)                            // Scene
AgentUI.setPlan(plan)                              // Plan
AgentUI.setActiveAction(0, "grasp_object")
AgentUI.completeAction(0)
AgentUI.setSystem({ agent: "executing", robot: "moving", vision: "ready" })
AgentUI.setConnection("sandbox", "ok")              // ok | error | unknown, déjà alimenté par cameras.js
AgentUI.setJoints(joints, z)                       // articulations en radians, altitude optionnelle en mètres (base_link)
AgentUI.setResult(missionResult)                   // MissionResult
AgentUI.setCamera("top", url)                     // déjà alimenté par cameras.js
```

Les deux points à brancher sont l’envoi de la consigne dans `components/chat.js` et l’arrêt d’urgence dans `app.js`.

### Demande de précision

```js
AgentUI.awaitClarification("Quel cube dois-je déplacer ?", (reponse) => {
  // Transmettre la réponse au backend quand il sera disponible.
}, [
  { label: "Le cube de gauche", object_id: "cube_blue_1" },
  { label: "Le cube de droite", object_id: "cube_blue_2" },
])
```

`awaitClarification(question, onAnswer, options)` interrompt les étapes simulées programmées, affiche la question dans la conversation et le bandeau (`clarification_needed`), passe l’agent en `waiting_user` et place le curseur dans le champ de réponse. Le menu et la démo restent bloqués. L’arrêt d’urgence reste accessible.

Le tableau `options` est facultatif. Sans choix, la saisie reste libre. Chaque choix fournit un `label` à insérer dans le champ et, éventuellement, un `object_id` à surligner au survol ou au focus clavier. Les choix apparaissent au-dessus du champ de saisie, tandis que la question reste dans la conversation. La sélection seule ne déclenche aucun rappel. Les choix disparaissent à la résolution de la question.

L’envoi d’une réponse non vide appelle automatiquement `AgentUI.resolveClarification()`, puis le rappel facultatif `onAnswer` une seule fois avec le texte sans espaces de début ni de fin. Un appel direct à `resolveClarification()` retire le bandeau et débloque les commandes sans lancer le rappel. Le backend devra lui aussi suspendre l’exécution jusqu’à la réponse. Le journal reste un affichage des événements reçus.

## Journal structuré

Le panneau « Journal » montre, pour chaque action, la décision, chaque commande envoyée au robot avec son résultat, puis la vérification. Il ne reçoit que des événements structurés via `AgentUI.logEvent(event)`. L'interface construit elle-même le texte affiché à partir des champs (identifiants de la scène, nombres, codes), et tout est échappé : aucun texte libre venu de l'extérieur n'est affiché tel quel, et aucun LLM ne réécrit l'historique (exigence de l'issue #15).

Quatre types d'événements :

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
```

| Champ | Rôle |
|---|---|
| `action` | Index de l'action dans `Plan.actions` (optionnel). Affiché « action 1, 2… ». |
| `object_id`, `destination_id` | Identifiants de la `Scene`, affichés « cube petit bleu », « plateau bleu ». |
| `reason`, `check` | Codes traduits par `REASON_FR` et `CHECK_FR` (`components/journal.js`) ; un code inconnu s'affiche tel quel. |
| `step` | Étape de `PICK_AND_PLACE_STEPS`, traduite par `STEP_FR`. |
| `tool`, `args` | `move_pose` (x, y, z en mètres), `move_joints` (degrés), `move_gripper` (`gripper` en degrés), comme dans `robot/robot_api.py`. |
| `id`, `command_id` | Lient un résultat à sa commande. Sans `command_id`, le résultat va à la dernière commande en attente. |
| `expected`, `observed` | Identifiant de la scène, nombre, texte ou petit objet `{ clé: valeur }`. |

Rendu : une commande s'affiche en attente (point bleu), puis passe à ✓ quand son résultat arrive, ou à ✕ avec l'`error_message`. En tête du panneau, un compteur indique le nombre de commandes et d'échecs. Les trois démos (`MOCK.DEMO(ui, scenarioId, playDemo)`) utilisent `AgentUI.logEvent`. S1 émet une décision, 10 commandes avec leurs résultats (retour au repos compris) et une vérification `object_on_platform`. S3 inclut un échec MoveIt suivi d'une reprise. En S9, le rappel `playDemo` programme la même séquence que S1 pour le cube choisi après la réponse (décision `clarification`).
