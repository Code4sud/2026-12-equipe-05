---
title: Agentic Robotics Challenge
subtitle: Ce que le jury attend de nous, en une page
---

# Le défi, en une phrase

Construire un agent IA qui reçoit une consigne en français, regarde les caméras, décide, pilote le bras robotique dans la simulation, puis **vérifie lui-même** que le résultat est bon.

Ce n'est pas un chatbot ni un diaporama : le jury veut voir l'agent percevoir, justifier et corriger.

## Ce qu'on doit rendre

- **Le code source** de la solution.
- **L'architecture** : quels modèles, quels frameworks, quels composants, et pourquoi.
- **Une vidéo de démonstration**, sans voix, où l'on voit en même temps l'agent, ses décisions et la simulation.

## La démo du jour J

- **8 min** de démo en direct, sans diaporama.
- **3 scénarios au choix**, dont le plus avancé que nous ayons réussi.
- **5 min** de questions du jury.

## Comment ça sera noté

| Critère | Poids |
| --- | --- |
| Réussite des missions | 30 % |
| Autonomie | 20 % |
| Explicabilité | 20 % |
| Adaptabilité | 15 % |
| Fiabilité et sécurité | 15 % |

À retenir : la réussite des missions ne pèse qu'un tiers. **60 % dépendent de la façon dont l'agent raisonne et se corrige.** Le jury doit voir ce qu'il observe, pourquoi il agit, et comment il contrôle le résultat.

## Les 9 scénarios (annexe A)

| ID | Niveau | Consigne | Ce qui est testé |
| --- | --- | --- | --- |
| S1 | 1 | Dépose le cube bleu sur le plateau bleu. | Pick & place simple |
| S2 | 1 | Dépose le grand cube jaune sur le plateau de droite. | Filtrage par taille + destination spatiale |
| S3 | 2 | Range tous les cubes sur les plateaux de même couleur. | Tri complet multi-objets |
| S4 | 2 | Mets les grands cubes sur le plateau rouge et les petits sur le bleu. | Règle fondée sur la taille |
| S5 | 3 | Prends le cube bleu situé le plus près du cube jaune. | Relation de proximité |
| S6 | 3 | Prends le troisième cube bleu à gauche du dernier jaune. | Ordre, comptage et relation spatiale |
| S7 | 3 | Range les petits cubes par couleur, sauf le bleu le plus à droite qui va sur le plateau jaune. | Règle avec exception |
| S8 | 4 | Range la scène selon les règles annoncées, puis vérifie le résultat. | Objectif global et contrôle final |
| S9 | 4 | Exécute le rangement ; si la consigne est ambiguë, demande une précision avant d'agir. | Dialogue et gestion de l'incertitude |

**Le piège à ne pas rater** : le résultat attendu change selon le scénario. S1 et S2 demandent de *déposer* sur le plateau désigné. S5 et S6 demandent seulement de *saisir* le bon cube. S8 exige une vérification en fin de course. Et dans S9, l'agent doit demander une précision avant d'agir si la consigne est ambiguë.

## Les quatre étapes attendues de l'agent

1. **Compréhension** : la phrase en langage naturel devient un objectif concret.
2. **Perception** : l'agent identifie les objets dans les images caméra.
3. **Planification** : il décompose la mission en actions robotiques.
4. **Vérification** : il pilote, contrôle le résultat et s'adapte s'il s'est trompé.

## Sur quoi on travaille

Une sandbox par équipe, accessible à distance :

- **VPN** : une invitation Tailscale, un compte par équipe.
- **Simulation** : `paiper-sandbox:608{i}`, ROS 2 / Gazebo, caméras RGB et profondeur.
- **API REST** : `paiper-sandbox:300{i}`, documentation Swagger sur `/docs`. États, commandes de mouvement, gestion des scénarios.
- **Liberté totale** sur les langages, frameworks et modèles IA.

Deux détails techniques qui vont compter : le bras est un **SO-101F à 6 axes** (shoulder pan, shoulder lift, elbow flex, wrist flex, wrist roll, gripper), et toutes les coordonnées cartésiennes s'expriment dans le **repère de base du robot, dont l'origine est à 2 cm au-dessus de la table**. Les points d'entrée utiles sont `/kinematics/forward/state/robot` et `/move/pose/manipulator`.

## Les bonus qui font la différence

- Piloter l'agent **à la voix**.
- **Mesurer et optimiser la consommation énergétique** de l'agent.

## Ce qu'on ne sait pas encore

- L'état de départ exact des scènes (nombre et position des cubes) : à découvrir dans la sandbox.

- La grille d'évaluation détaillée derrière chaque critère.
