/* Données factices pour poser le layout.
   Les formes suivent agent/models.py (Scene, Instruction, Plan, MissionResult)
   pour qu'il suffise ensuite de brancher les vraies données. */

window.MOCK = (() => {
  const SCENARIOS = [
    { id: "S1", label: "S1 — Pick & place simple", prompt: "Dépose le cube bleu sur le plateau bleu." },
    { id: "S2", label: "S2 — Taille + destination", prompt: "Dépose le grand cube jaune sur le plateau de droite." },
    { id: "S3", label: "S3 — Tri multi-objets", prompt: "Range tous les cubes sur les plateaux de même couleur." },
    { id: "S4", label: "S4 — Règle de taille", prompt: "Mets les grands cubes sur le plateau rouge et les petits sur le bleu." },
    { id: "S5", label: "S5 — Proximité", prompt: "Prends le cube bleu situé le plus près du cube jaune." },
    { id: "S6", label: "S6 — Ordre et comptage", prompt: "Prends le troisième cube bleu à gauche du dernier jaune." },
    { id: "S7", label: "S7 — Règle avec exception", prompt: "Range les petits cubes par couleur, sauf le bleu le plus à droite qui va sur le plateau jaune." },
    { id: "S8", label: "S8 — Objectif global", prompt: "Range la scène selon les règles annoncées, puis vérifie le résultat." },
    { id: "S9", label: "S9 — Ambiguïté", prompt: "Exécute le rangement ; si la consigne est ambiguë, demande une précision avant d'agir." },
  ];

  // Scene (pixels dans l'image du dessus, 1280×720)
  const SCENE = {
    objects: [
      { id: "cube_blue_1", type: "cube", color: "blue", size: "small", pixel: { u: 430, v: 273 }, position: { x: 0.21, y: 0.08, z: 0.01 } },
      { id: "cube_blue_2", type: "cube", color: "blue", size: "small", pixel: { u: 600, v: 240 }, position: { x: 0.24, y: 0.02, z: 0.01 } },
      { id: "cube_red_1", type: "cube", color: "red", size: "large", pixel: { u: 840, v: 450 }, position: { x: 0.15, y: -0.09, z: 0.015 } },
      { id: "cube_yellow_1", type: "cube", color: "yellow", size: "large", pixel: { u: 720, v: 345 }, position: { x: 0.19, y: -0.04, z: 0.015 } },
      { id: "ball_yellow_1", type: "ball", color: "yellow", size: "small", pixel: { u: 460, v: 210 }, position: null },
    ],
    platforms: [
      { id: "platform_yellow", color: "yellow", pixel: { u: 430, v: 262 }, position: { x: 0.22, y: 0.09 } },
      { id: "platform_blue", color: "blue", pixel: { u: 780, v: 262 }, position: { x: 0.22, y: -0.07 } },
      { id: "platform_red", color: "red", pixel: { u: 940, v: 450 }, position: { x: 0.14, y: -0.12 } },
    ],
  };

  const PLAN = {
    actions: [
      { object_id: "cube_blue_1", destination_id: "platform_blue", steps: ["approach_object", "open_gripper", "grasp_object", "lift_object", "move_to_destination", "lower_object", "release_object", "verify_result"], waypoints: [] },
      { object_id: "cube_red_1", destination_id: "platform_red", steps: ["approach_object", "open_gripper", "grasp_object", "lift_object", "move_to_destination", "lower_object", "release_object", "verify_result"], waypoints: [] },
      { object_id: "cube_yellow_1", destination_id: "platform_yellow", steps: ["approach_object", "open_gripper", "grasp_object", "lift_object", "move_to_destination", "lower_object", "release_object", "verify_result"], waypoints: [] },
    ],
  };

  const JOINTS = [
    { name: "shoulder_pan", value: 0.12, min: -1.9, max: 1.9 },
    { name: "shoulder_lift", value: -0.4, min: -1.7, max: 1.7 },
    { name: "elbow_flex", value: 0.9, min: -1.6, max: 1.6 },
    { name: "wrist_flex", value: 0.3, min: -1.6, max: 1.6 },
    { name: "wrist_roll", value: 0.0, min: -2.7, max: 2.7 },
    { name: "gripper", value: 0.6, min: 0, max: 1.7 },
  ];

  /* Démo scénarisée (S3) : [délai ms, fonction(ui)].
     Sert uniquement à voir vivre le layout. */
  const DEMO = (ui) => [
    [0, () => { ui.reset(); ui.setMission("S3"); ui.setConnection("sandbox", "ok"); ui.setSystem({ agent: "idle", robot: "idle", api: "connected" }); }],
    [400, () => ui.addMessage("user", SCENARIOS[2].prompt)],
    [700, () => { ui.setPhase("understand"); ui.setSystem({ agent: "thinking" }); ui.addThought("understand", "Consigne reçue, appel du parseur LLM."); }],
    [1400, () => ui.addThought("understand", "Objectif : <code>sort_objects</code>, règle : cubes → plateau <code>same_color_as_object</code>.")],
    [1900, () => { ui.setPhase("perceive"); ui.addThought("perceive", "Capture caméra du dessus, détection des cubes et plateaux."); }],
    [2700, () => { ui.setScene(SCENE); ui.addThought("perceive", "4 objets détectés (3 cubes, 1 balle), 3 plateaux."); ui.addMessage("agent", "J'ai identifié les cubes et les zones de dépôt."); }],
    [3100, () => ui.addThought("perceive", "La balle jaune est ignorée : la règle ne concerne que les cubes.", "warn")],
    [3600, () => { ui.setPhase("plan"); ui.addThought("plan", "Ordre choisi : du plus proche de la pince au plus éloigné."); }],
    [4200, () => { ui.setPlan(PLAN); ui.addThought("plan", "Plan validé : 3 actions, 24 étapes, toutes dans l'espace de travail.", "ok"); ui.addMessage("agent", "Je prépare les manipulations."); }],
    [4800, () => { ui.setPhase("execute"); ui.setSystem({ agent: "executing", robot: "moving" }); ui.setActiveAction(0, "approach_object"); ui.highlight("cube_blue_1"); ui.addMessage("agent", "Déplacement du cube bleu en cours.", "progress"); }],
    [5400, () => { ui.setActiveAction(0, "grasp_object"); ui.setJoints(JOINTS.map(j => ({ ...j, value: j.value + 0.3 }))); ui.addThought("execute", "Saisie <code>cube_blue_1</code> à z = 0.010 m.") }],
    [6000, () => ui.setActiveAction(0, "move_to_destination")],
    [6600, () => { ui.completeAction(0); ui.addThought("verify", "cube_blue_1 détecté sur platform_blue.", "ok"); }],
    [7000, () => { ui.setActiveAction(1, "approach_object"); ui.highlight("cube_red_1"); ui.addMessage("agent", "Déplacement du cube rouge en cours.", "progress"); }],
    [7600, () => { ui.addThought("execute", "MoveIt failed sur l'approche : nouvelle tentative avec une approche plus haute.", "error"); ui.setSystem({ robot: "error" }); }],
    [8300, () => { ui.setSystem({ robot: "moving" }); ui.setActiveAction(1, "release_object"); }],
    [8900, () => { ui.completeAction(1); ui.setActiveAction(2, "grasp_object"); ui.highlight("cube_yellow_1"); }],
    [9600, () => ui.completeAction(2)],
    [9900, () => { ui.setPhase("verify"); ui.setSystem({ agent: "verifying", robot: "idle" }); ui.addThought("verify", "Nouvelle capture, comparaison avec l'état attendu."); }],
    [10700, () => {
      ui.setPhase("done");
      ui.setSystem({ agent: "done" });
      ui.addThought("verify", "3 cubes sur le plateau de leur couleur.", "ok");
      ui.setResult({ status: "success", attempts: 4, last_error: null, explanation: "Les 3 cubes sont sur le plateau de leur couleur. Une reprise sur cube_red_1 après un échec MoveIt." });
      ui.addMessage("agent", "Mission terminée : les 3 cubes sont rangés, vérification faite.");
    }],
  ];

  return { SCENARIOS, SCENE, PLAN, JOINTS, DEMO };
})();
