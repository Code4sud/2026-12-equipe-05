"""Commentaires du chat construits uniquement à partir des événements de la mission."""

from collections import Counter

from agent.models import MissionResult, Plan, Scene, SceneObject

_COULEURS = {"blue": "bleu", "red": "rouge", "yellow": "jaune"}
_NOMBRES = ("zéro", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix")


def observation(scene: Scene, saisie: bool) -> str:
    compte = Counter(obj.type for obj in scene.objects)
    groupes = []
    for n, nom in [(compte["cube"], "cube"), (compte["ball"], "balle"),
                   (0 if saisie else len(scene.platforms), "plateau")]:
        if n:
            nombre = _NOMBRES[n] if n < len(_NOMBRES) else str(n)
            if n == 1 and nom == "balle":
                nombre = "une"
            pluriel = "" if n == 1 else ("x" if nom == "plateau" else "s")
            groupes.append(f"{nombre} {nom}{pluriel}")
    if not groupes:
        return "Je ne distingue aucun objet."
    dernier = groupes.pop()
    return "Je vois " + (", ".join(groupes) + " et " if groupes else "") + dernier + "."


def _objet(obj: SceneObject, *, approche: bool) -> str:
    balle = obj.type == "ball"
    if approche:
        mots = ["de la" if balle else "du"]
    else:
        mots = ["la" if balle else "le"]
    if approche and obj.size:
        mots.append(("petit" if obj.size == "small" else "grand") + ("e" if balle else ""))
    mots.append("balle" if balle else "cube")
    if obj.color:
        mots.append("bleue" if balle and obj.color == "blue" else _COULEURS[obj.color])
    return " ".join(mots)


class Commentaire:
    """État local à une tentative, sans incidence sur la mémoire du modèle."""

    def __init__(self, plan: Plan, scene: Scene, tri: bool, progression: tuple[int, int] | None = None):
        self.actions = plan.actions
        self.objets = {obj.id: obj for obj in scene.objects}
        self.plateaux = {p.id: "plateau " + _COULEURS[p.color] for p in scene.platforms}
        self.tri = tri
        self.progression = progression  # tri : (rang du cube, nombre de cubes à ranger)
        self.confirmee = False
        self.reprise = False
        self.echec = False

    def etape(self, args: dict, erreur: str | None) -> str | None:
        i, phase, geste = args["action"], args["phase"], args["step"]
        if i is None:
            return None
        action = self.actions[i]
        obj = self.objets[action.object_id]
        nom = "balle" if obj.type == "ball" else "cube"
        article = "la" if obj.type == "ball" else "le"
        debut = "start" not in args
        if phase == "pick" and geste == "verify_result" and not debut:
            self.confirmee = erreur is None
            self.reprise = not self.confirmee
            if erreur:
                self.echec = True
                # Seul ce diagnostic de GraspChecker établit la fermeture à vide.
                if erreur.endswith(" : la pince a atteint sa consigne de fermeture"):
                    return "La pince s’est refermée à vide."
                return "Je ne peux pas confirmer la prise."
            self.echec = False
        elif erreur:
            self.echec = True
            return "Le mouvement n’a pas pu aboutir."
        elif phase == "pick" and geste == "approach" and debut:
            if self.reprise:
                self.reprise = False
                return "Je retente la saisie."
            self.confirmee = False
            rang = ""
            if self.tri or len(self.actions) > 1:
                n, total = self.progression or (i + 1, len(self.actions))
                rang = f"{nom.capitalize()} {n} sur {total}. "
            return f"{rang}Je me positionne au-dessus {_objet(obj, approche=True)}."
        elif phase == "pick" and geste == "lift" and debut:
            if action.destination_id is None:
                return "Je soulève la pince."
        elif phase == "place" and geste == "approach":
            destination = self.plateaux[action.destination_id]
            if debut:
                prise = "La prise a été confirmée. " if self.confirmee else ""
                return f"{prise}Je me dirige vers le {destination}."
            return f"Je suis au-dessus du {destination}. Je vais déposer {article} {nom}."
        elif phase == "place" and geste == "retract" and debut and i == len(self.actions) - 1:
            return "Je dégage la vue pour vérifier le résultat."
        return None

    def succes(self) -> str:
        if self.tri:
            return "Mission réussie ! Le tri est conforme aux consignes."
        if len(self.actions) > 1:
            return f"Mission réussie ! Les {len(self.actions)} objets sont à la destination demandée."
        action = self.actions[0]
        obj = self.objets[action.object_id]
        cible = _objet(obj, approche=False).capitalize()
        lieu = "dans la pince" if action.destination_id is None else "sur le " + self.plateaux[action.destination_id]
        return f"Mission réussie ! {cible} est {lieu}."


def conclusion(resultat: MissionResult, commentaire: Commentaire | None) -> str | None:
    if resultat.status == "clarification_needed":
        return None
    if resultat.success:
        if "SCENE_FILE" in resultat.explanation:
            return "Mouvement terminé. La scène figée ne permet pas de vérifier le résultat."
        return commentaire.succes() if commentaire else "Mission réussie !"
    raison = resultat.last_error or ""
    if commentaire and commentaire.progression and "observation impossible" not in raison:
        portee = " Au moins un objet est hors de portée." if "hors de portée" in raison else ""
        return f"Le rangement est incomplet.{portee}"
    if "hors de portée" in raison:
        return "Je m’arrête. La cible est hors de portée."
    if "observation impossible" in raison:
        return "Je m’arrête. Je ne peux pas observer la scène."
    if commentaire and commentaire.echec:
        return "J’arrête la mission après cet échec."
    if "consigne incomprise" in raison:
        return "Je n’ai pas compris la consigne."
    return "Mission interrompue. Je n’ai pas pu confirmer le résultat."
