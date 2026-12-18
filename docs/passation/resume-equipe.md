# Branche `test/10+15` · résumé

C'est une branche de test qui s'est emballée. Elle est très brouillon.
Rien n'est fusionné dans `main`.

---

## Rendre un scénario viable sans intervention

Un agent de code (Claude Code, Codex…) peut faire réussir un scénario tout seul.
Il lance les essais, regarde les photos, corrige le code et recommence jusqu'à 3 succès sur 3.

**Mode d'emploi :**

1. Lancer la démo (commande ci-dessous) et attendre qu'elle soit prête.
2. Ouvrir [prompt-optimisation-scenario.md](prompt-optimisation-scenario.md).
3. Remplacer `{SCENARIO}`, `{SEEDS}`, `{MODE}`, `{BUDGET}` et `{NON_REGRESSION}`. Par exemple : `S2`, `1 2 3`, `--sans-llm`, `3 h`, `S1`.
4. Coller le prompt dans l'agent, à la racine du dépôt.
5. Ne plus toucher au robot pendant qu'il travaille.
6. À la fin, lire son rapport dans `logs/banc/`.

**Ce que l'agent garantit :**

- Un seul changement à la fois, gardé seulement s'il améliore la mesure.
- Un commit par correction, tests compris.
- Un succès doit se voir sur les photos.
- 3/3 sur la même version du code, sans casser S1.

**Prochaine cible : S2.** Il est à 0/3 à cause des grands cubes.

---

## Lancer le serveur Python et l'interface

```bash
./interface/lancer_demo.sh               # Oreus, puis Gemini, puis règles locales
./interface/lancer_demo.sh --sans-llm    # règles locales uniquement
```

Le script ouvre le backend (port 8791), la page (port 8765) et Chrome.
Il faut le relancer après chaque modification du code Python.

---

## Ce qui a changé, en bref

- **LLM** : il ne fait que traduire la consigne en JSON. Python décide du reste.
- **Bras** : saisie verticale par cinématique inverse, plus précise et plus rapide.
- **S1** : 3 succès sur 3, environ 3 min par mission.
- **Essais** : `scripts/banc.py` et `scripts/survol.py` testent sans l'interface.
- **Interface** : la fausse démo est supprimée. Le plan suit maintenant la mission réelle.
- **Campagne S2 à S9** : aucun scénario validé, mais chaque échec a une cause identifiée.
