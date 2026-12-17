# Interface — console de l'agent

HTML, CSS et JS sans dépendance ni build. La page est `index.html` à la racine du dépôt (publiée telle quelle par GitHub Pages) ; ce dossier contient ses styles et scripts. Les données affichées sont factices (`mock.js`) tant que le backend n'est pas branché.

```bash
python3 -m http.server 8765   # depuis la racine du dépôt
```

Puis ouvrir http://127.0.0.1:8765. « Rejouer une démo » joue une mission S3 scénarisée.

## Caméras

`cameras.js` affiche en direct la caméra du dessus et celle de la pince, à partir des routes de `robot/robot_api.py` et de l'adresse de `config/settings.py`. Il faut être sur le Tailscale de l'équipe.

- Autre sandbox : `?sandbox=http://hote:port`
- Cadence : `?cam_ms=500` (délai minimal entre deux images d'une même caméra)
- La pastille « Sandbox » et le badge « API REST » suivent la réussite des images.
- Sur GitHub Pages (HTTPS), le navigateur bloque les images de la sandbox, qui est en HTTP. Sur le poste de démo, dans Chrome : cadenas → Paramètres du site → Contenu non sécurisé → Autoriser, puis recharger. En local (`http://127.0.0.1`), rien à faire.
- La profondeur n'est pas affichée : il faut lire les octets du PNG 16 bits, ce que l'absence d'en-tête CORS empêche. À faire passer par le backend.

## Layout

| Zone | Contenu | Données (`agent/models.py`) |
|---|---|---|
| Barre du haut | Mission, scénario S1–S9, connexion sandbox, arrêt d'urgence | — |
| Colonne gauche | Conversation (consigne, réponses, demandes de précision, micro) | `Instruction.clarification_needed` |
| Centre haut | Caméra du dessus avec détections, caméra pince | `Scene` (pixels dans l'image du dessus, 1280×720) |
| Centre bas | Raisonnement horodaté par phase | — |
| Droite haut | Plan d'action avec progression | `Plan.actions[].steps` |
| Droite bas | État agent, robot, API, vision, scène, articulations, résultat | `MissionResult` |

## Brancher le backend

Tout passe par `window.AgentUI` (`app.js`) :

```js
AgentUI.addMessage("agent", "texte", "question")   // variantes : progress | question | error
AgentUI.addThought("perceive", "texte", "warn")    // phases : understand, perceive, plan, execute, verify
AgentUI.setPhase("plan")
AgentUI.setScene(scene)                            // Scene
AgentUI.setPlan(plan)                              // Plan
AgentUI.setActiveAction(0, "grasp_object")
AgentUI.completeAction(0)
AgentUI.setSystem({ agent: "executing", robot: "moving", api: "connected" })
AgentUI.setResult(missionResult)                   // MissionResult
AgentUI.setCamera("top", url)                     // déjà alimenté par cameras.js
```

Les `TODO` dans `app.js` marquent les points à brancher : envoi de la consigne, micro, arrêt d'urgence.
