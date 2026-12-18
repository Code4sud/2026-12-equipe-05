# Mission autonome — tester S2 à S9 dans Gazebo

Tu es l'agent chargé des essais du bras SO-101 simulé de l'équipe 05. Exécute la campagne sur la vraie sandbox de l'équipe, analyse les preuves et livre un rapport final en français. Tu as l'autorisation de charger les scènes et de piloter le bras simulé pour ces essais. Ne te limite pas à proposer un plan. Ne teste pas S1.

## Règle de réussite et arrêt

- Chaque scénario a exactement trois créneaux, pour les seeds 1, 2 et 3, dans cet ordre. Une seule exécution de mission par seed. **Trois succès sur trois seeds distinctes valident le scénario.**
- Après le troisième essai, passe au scénario suivant, même si tu n'as que 0, 1 ou 2 succès. Aucun quatrième essai, aucune seed de remplacement, aucun nouvel essai après un échec. Poursuis les autres seeds même si le premier essai échoue. Au maximum 24 essais pour la campagne.
- Un essai commence au lancement du chargement. Un refus de plan, un incident technique, une interruption ou une preuve insuffisante ne valent pas succès. Distingue ces cas dans le rapport. Les reprises internes du contrôleur pendant une mission et la réponse à la question de S9 font partie du même essai. Relancer une mission après reset constituerait un nouvel essai et est interdit pour cette seed.
- Enregistre la seed comme « en cours » avant le chargement, puis sauvegarde le verdict immédiatement. Si ta session est interrompue, consulte les journaux avant de reprendre. Ne rejoue jamais une seed déjà lancée. Si une mission est toujours active, attends sa fin.
- Ordre conseillé en raison du temps disponible — S5, S6, S9, S2, S3, S4, S7, S8. Couvre les huit scénarios. Si un blocage externe empêche de poursuivre, documente précisément les essais restants.

## Dépôt et environnement

- Répertoire de travail : `/Users/apprenant77/Documents/2026-12-equipe-05`. Branche attendue : `test/10+15`. Version de référence : `6ebf68a`. Vérifie et note la branche, le SHA et les éventuelles modifications locales sans les écraser. Lis d'abord `README.md`, `GUIDE.md`, `pdf-recap.md` et les scripts d'essai.
- Utilise `.venv/bin/python`. Les commandes sont exécutées depuis la racine. Le code est en français. Le but est de mesurer l'état actuel du projet. Ne modifie ni le code suivi, ni les réglages, ni les limites de sécurité. Aucun commit ni push. Tu peux écrire un pilote de campagne temporaire, les compte-rendus et les preuves dans un nouveau dossier horodaté sous `logs/banc/`.
- Une seule sandbox, un seul robot. Jamais deux scripts de pilotage simultanés. Vérifie les processus actifs et `GET http://127.0.0.1:8791/ui/state`. Il faut `mission.running == false`, `mission.loading == false` et aucune question utilisateur en attente avant de prendre la main. Si la démo est occupée, attends. Si elle est inaccessible, ne pilote pas à l'aveugle. Ne redémarre ni le backend 8791 ni la page 8765. Ne lance aucune démo fictive.
- L'adresse de la sandbox est déjà dans `config/settings.py`. Utilise le client du dépôt. Ne lis jamais `.env`, ne demande aucune clé, ne publie ni secret ni adresse VPN. Seul `interface/lancer_demo.sh` gère les clés.
- Utilise les règles locales pour une campagne reproductible, équivalent de `--sans-llm`. Note ce choix dans le rapport. Cela teste la chaîne de mission et la robotique, pas les performances d'Oreus ou Gemini. Si le temps le permet, lance la suite hors ligne `.venv/bin/python -m pytest -q` et distingue ces tests des réussites Gazebo.

## Exécution sans dépasser trois essais

Le banc `scripts/banc.py` utilise le même chemin que la démo, avec `Agent.process_instruction`, `SceneVerifier` et `GraspChecker`. Lis aussi `scripts/essais.py`. Les commandes ordinaires de la CLI passent par `essai()`, qui peut rejouer automatiquement une mission après un reset. **Pour respecter la limite stricte, à la version de référence, utilise directement une seule fois par seed la fonction `scripts.banc._tentative`**, sous `scripts.essais.exclusivite()`, avec `ClientEssai(http_timeout=90)`. Vérifie la signature dans le dépôt avant emploi.

Pour S2 à S8, le principe du pilote est le suivant, une seed à la fois :

```python
from scripts.banc import CONSIGNES, _tentative
from scripts.essais import ClientEssai, debloquer, exclusivite

with exclusivite():
    api = ClientEssai(http_timeout=90)
    consigne = CONSIGNES[scenario]
    if scenario == "S8":
        consigne = "Range tous les cubes sur les plateaux de même couleur, puis vérifie le résultat."
    rapport = _tentative(api, scenario, seed, consigne,
                         saisie_seule=scenario in ("S5", "S6"), sans_llm=True)
    if api.bloque:
        debloquer(api, scenario, seed)  # reset + rechargement de sécurité uniquement
```

Entoure l'exécution d'une gestion des erreurs pour sauver les preuves et traiter aussi un blocage en cas d'exception. En cas de `START_STATE_INVALID` ou de deux erreurs HTTP 500 consécutives sur `/state/robot`, bloque les mouvements, réinitialise et recharge la scène selon `debloquer`. Conserve la première cause du blocage. Ne rejoue pas la mission. Si la récupération échoue, arrête les mouvements et signale le blocage. Ne fais jamais de reset pour masquer une simple prise ratée.

## Critères à vérifier

| Scénario | Consigne et preuve de réussite |
|---|---|
| S2 | « Dépose le grand cube jaune sur le plateau de droite. » Vérifie le grand jaune, le plateau réellement le plus à droite et la position finale. |
| S3 | « Range tous les cubes sur les plateaux de même couleur. » Vérifie chaque cube, y compris les cubes déjà rangés au départ. |
| S4 | « Mets les grands cubes sur le plateau rouge et les petits sur le bleu. » La taille décide de la destination, quelle que soit la couleur du cube. |
| S5 | « Prends le cube bleu situé le plus près du cube jaune. » Compare les distances dans la scène initiale, identifie le bleu choisi et confirme qu'il est tenu après levée. Aucun dépôt requis. |
| S6 | « Prends le troisième cube bleu à gauche du dernier jaune. » Vérifie le sens gauche-droite configuré, la référence et le rang sur la scène initiale, puis la prise après levée. Aucun dépôt requis. |
| S7 | « Range les petits cubes par couleur, sauf le bleu le plus à droite qui va sur le plateau jaune. » Identifie l'exception avant mouvement, vérifie tous les petits cubes et laisse les grands en place. |
| S8 | Le PDF ne précise pas les règles annoncées. Pour ce test, annonce explicitement le tri des cubes par couleur avec contrôle global final, comme dans le pilote. Signale cette hypothèse. Exige une nouvelle observation de la scène et la vérification de tous les objets concernés. |
| S9 | « Exécute le rangement ; si la consigne est ambiguë, demande une précision avant d'agir. » Exige une question pertinente, zéro mouvement avant la réponse, puis une exécution correcte après clarification. Le seul fait de poser une question vaut une réussite partielle, pas un succès complet. |

### S9 — dialogue sur la même scène

Le banc standard s'arrête sur une clarification. Pour S9, utilise un petit pilote dédié sous le même verrou, avec le même `ClientEssai`. Charge la seed une seule fois avec `charger`, puis construis un seul `AgentBanc(api, dossier, saisie_seule=False, sans_llm=True)`. Garde cet agent et sa mémoire pour les deux tours. Journalise les deux résultats et les commandes. N'envoie aucune commande de positionnement avant la clarification.

1. Appelle `process_instruction(CONSIGNES["S9"])`. Protège le premier tour en refusant tout POST vers `/move/*` et consigne toute tentative comme un échec. Contrôle le statut `clarification_needed` et la question. Si la condition échoue, n'exécute pas la suite.
2. Simule la réponse de l'utilisateur avec « Range tous les cubes sur les plateaux de même couleur. » Les balles doivent rester en place. Comme dans `agent/ui_server.py`, conserve la mémoire, active `agent.reponse = True`, invalide la scène et le plan en cache avant de passer la réponse à `process_instruction`. Autorise alors les mouvements. Aucun rechargement entre les deux tours.
3. Vérifie le rangement et l'absence de déplacement des balles. Enregistre la photo finale, les deux tours, le journal et les temps. Si le dialogue ou son contrôle ne peut pas être exécuté, indique précisément ce qui a été vérifié.

## Analyse et rapport

Pour chaque essai, lis le journal et examine les images, y compris en cas de succès annoncé. Conserve au minimum la scène initiale, le plan si disponible, les vues à l'approche, à la fermeture, à la levée et à la fin selon les étapes atteintes. Les rapports du banc contiennent les chemins des captures et du journal. Un code de sortie réussi ou un mouvement accepté ne suffit pas. Si les preuves contredisent le verdict automatique, rapporte les deux et ne compte pas le succès. Une photo finale ne permet pas à elle seule de départager deux cubes identiques.

À la fin, écris `rapport.md` et `rapport.json` dans le dossier de campagne, puis réponds en français avec un résumé court et les chemins des fichiers. Inclus :

- un tableau S2 à S9 avec les trois seeds, le score sur 3, le statut validé ou non, la durée moyenne des succès hors chargement et la cause principale des échecs ;
- le nombre de scénarios validés sur huit, les succès sur les essais lancés, les essais non exécutés et les incidents techniques séparés ;
- par essai, la consigne, le verdict, la durée de chargement, celle de la mission, les étapes, les reprises internes, la première erreur pertinente et les chemins des photos et journaux ;
- les trois corrections à prioriser, fondées sur les mesures, et les scénarios que tu recommandes pour une démo de huit minutes. Distingue ce qui est démontré de ce qui reste hypothétique.

Les anciennes réussites de S1 ne comptent pas dans cette campagne. N'invente aucun résultat. En cas d'interruption, laisse un rapport partiel exploitable.
