/* Données factices pour poser le layout.

   Les formes suivent agent/models.py (Scene, Instruction, Plan, MissionResult)
   pour qu'il suffise ensuite de brancher les vraies données. */

window.MOCK = (() => {
  /* =========================================================================
     Scénarios du challenge (annexe A)
     ========================================================================= */

  const SCENARIOS = [
    {
      id: "S1",
      label: "S1 — Pick & place simple",
      prompt: "Dépose le cube bleu sur le plateau bleu.",
    },
    {
      id: "S2",
      label: "S2 — Taille + destination",
      prompt: "Dépose le grand cube jaune sur le plateau de droite.",
    },
    {
      id: "S3",
      label: "S3 — Tri multi-objets",
      prompt: "Range tous les cubes sur les plateaux de même couleur.",
    },
    {
      id: "S4",
      label: "S4 — Règle de taille",
      prompt: "Mets les grands cubes sur le plateau rouge et les petits sur le bleu.",
    },
    {
      id: "S5",
      label: "S5 — Proximité",
      prompt: "Prends le cube bleu situé le plus près du cube jaune.",
    },
    {
      id: "S6",
      label: "S6 — Ordre et comptage",
      prompt: "Prends le troisième cube bleu à gauche du dernier jaune.",
    },
    {
      id: "S7",
      label: "S7 — Règle avec exception",
      prompt: "Range les petits cubes par couleur, "
        + "sauf le bleu le plus à droite qui va sur le plateau jaune.",
    },
    {
      id: "S8",
      label: "S8 — Objectif global",
      prompt: "Range la scène selon les règles annoncées, puis vérifie le résultat.",
    },
    {
      id: "S9",
      label: "S9 — Ambiguïté",
      prompt: "Exécute le rangement ; "
        + "si la consigne est ambiguë, demande une précision avant d'agir.",
    },
  ];

  /* =========================================================================
     Scene : pixels dans l'image du dessus (1280×720), positions en mètres
     ========================================================================= */

  function cube(id, color, size, u, v, position) {
    return { id, type: "cube", color, size, pixel: { u, v }, position };
  }

  function platform(id, color, u, v, position) {
    return { id, color, pixel: { u, v }, position };
  }

  const SCENE = {
    objects: [
      cube("cube_blue_1", "blue", "small", 430, 273, { x: 0.21, y: 0.08, z: 0.01 }),
      cube("cube_blue_2", "blue", "small", 600, 240, { x: 0.24, y: 0.02, z: 0.01 }),
      cube("cube_red_1", "red", "large", 840, 450, { x: 0.15, y: -0.09, z: 0.015 }),
      cube("cube_yellow_1", "yellow", "large", 720, 345, { x: 0.19, y: -0.04, z: 0.015 }),
      {
        id: "ball_yellow_1",
        type: "ball",
        color: "yellow",
        size: "small",
        pixel: { u: 460, v: 210 },
        position: null, // pas encore calibrée
      },
    ],
    platforms: [
      platform("platform_yellow", "yellow", 430, 262, { x: 0.22, y: 0.09 }),
      platform("platform_blue", "blue", 780, 262, { x: 0.22, y: -0.07 }),
      platform("platform_red", "red", 940, 450, { x: 0.14, y: -0.12 }),
    ],
  };

  /* =========================================================================
     Plan : une action pick and place par cube
     ========================================================================= */

  const PICK_AND_PLACE_STEPS = [
    "approach_object",
    "open_gripper",
    "grasp_object",
    "lift_object",
    "move_to_destination",
    "lower_object",
    "release_object",
    "verify_result",
  ];

  function pickAndPlace(objectId, destinationId) {
    return {
      object_id: objectId,
      destination_id: destinationId,
      steps: PICK_AND_PLACE_STEPS,
      waypoints: [],
    };
  }

  const PLAN = {
    actions: [
      pickAndPlace("cube_blue_1", "platform_blue"),
      pickAndPlace("cube_red_1", "platform_red"),
      pickAndPlace("cube_yellow_1", "platform_yellow"),
    ],
  };

  /* =========================================================================
     Articulations du SO-101 (radians)
     ========================================================================= */

  const JOINTS = [
    { name: "shoulder_pan", value: 0, min: -1.9, max: 1.9 },
    { name: "shoulder_lift", value: -1.0, min: -1.7, max: 1.7 },
    { name: "elbow_flex", value: 1.4, min: -1.6, max: 1.6 },
    { name: "wrist_flex", value: 0.6, min: -1.6, max: 1.6 },
    { name: "wrist_roll", value: 0, min: -2.7, max: 2.7 },
    { name: "gripper", value: 0.3, min: 0, max: 1.7 },
  ];

  // Postures approximatives du bras, pour que la démo le fasse bouger.
  const ARM = {
    home: { shoulder_lift: -1.0, elbow_flex: 1.4, wrist_flex: 0.6 },
    high: { shoulder_lift: -0.15, elbow_flex: 1.15, wrist_flex: 0.6 },
    low: { shoulder_lift: 0.65, elbow_flex: 0.35, wrist_flex: 1.05 },
  };
  const GRIPPER_OPEN = 1.2;
  const GRIPPER_CLOSED = 0.25;

  // pan : orientation de la base vers la cible (atan2(y, x) de sa position).
  function pose(pan, height, gripper, roll = 0) {
    const values = { ...ARM[height], shoulder_pan: pan, wrist_roll: roll, gripper };
    return JOINTS.map((joint) => ({ ...joint, value: values[joint.name] }));
  }

  /* =========================================================================
     Démo scénarisée (S3), uniquement pour voir vivre le layout.
     Chaque entrée : [délai en ms depuis le début, action à jouer].
     ========================================================================= */

  function DEMO(ui) {
    const steps = [];
    let clock = 0;

    // Programme `run` `delayMs` après l'étape précédente.
    function after(delayMs, run) {
      clock += delayMs;
      steps.push([clock, run]);
    }

    // Les huit étapes d'un pick and place, avec les postures correspondantes.
    function pickAndPlace(index, objectPan, destinationPan) {
      after(700, () => {
        ui.setActiveAction(index, "approach_object");
        ui.setJoints(pose(objectPan, "high", GRIPPER_CLOSED, 0.2));
      });
      after(700, () => {
        ui.setActiveAction(index, "open_gripper");
        ui.setJoints(pose(objectPan, "high", GRIPPER_OPEN, 0.2));
      });
      after(700, () => {
        ui.setActiveAction(index, "grasp_object");
        ui.setJoints(pose(objectPan, "low", GRIPPER_OPEN, 0.2));
      });
      after(600, () => {
        ui.setJoints(pose(objectPan, "low", GRIPPER_CLOSED, 0.2));
      });
      after(600, () => {
        ui.setActiveAction(index, "lift_object");
        ui.setJoints(pose(objectPan, "high", GRIPPER_CLOSED));
      });
      after(800, () => {
        ui.setActiveAction(index, "move_to_destination");
        ui.setJoints(pose(destinationPan, "high", GRIPPER_CLOSED));
      });
      after(700, () => {
        ui.setActiveAction(index, "lower_object");
        ui.setJoints(pose(destinationPan, "low", GRIPPER_CLOSED));
      });
      after(600, () => {
        ui.setActiveAction(index, "release_object");
        ui.setJoints(pose(destinationPan, "low", GRIPPER_OPEN));
      });
      after(600, () => {
        ui.setActiveAction(index, "verify_result");
        ui.setJoints(pose(destinationPan, "high", GRIPPER_CLOSED));
      });
    }

    after(0, () => {
      ui.reset();
      ui.setMission("S3");
      ui.setConnection("sandbox", "ok");
      ui.setSystem({ agent: "idle", robot: "idle" });
      ui.setJoints(JOINTS);
    });

    after(400, () => {
      ui.addMessage("user", SCENARIOS[2].prompt);
    });

    // --- Compréhension -----------------------------------------------------
    after(400, () => {
      ui.setPhase("understand");
      ui.setSystem({ agent: "thinking" });
      ui.addThought("understand", "Consigne reçue, appel du parseur LLM.");
    });

    after(900, () => {
      ui.addThought(
        "understand",
        "Objectif : <code>sort_objects</code>, "
          + "règle : cubes → plateau <code>same_color_as_object</code>."
      );
    });

    // --- Perception --------------------------------------------------------
    after(700, () => {
      ui.setPhase("perceive");
      ui.setSystem({ vision: "busy" });
      ui.addThought("perceive", "Capture caméra du dessus, détection des cubes et plateaux.");
    });

    after(900, () => {
      ui.setScene(SCENE);
      ui.addThought("perceive", "4 objets détectés (3 cubes, 1 balle), 3 plateaux.");
      ui.addMessage("agent", "J'ai identifié les cubes et les zones de dépôt.");
    });

    after(500, () => {
      ui.addThought(
        "perceive",
        "La balle jaune est ignorée : la règle ne concerne que les cubes.",
        "warn"
      );
    });

    // --- Planification -----------------------------------------------------
    after(600, () => {
      ui.setPhase("plan");
      ui.addThought("plan", "Ordre choisi : du plus proche de la pince au plus éloigné.");
    });

    after(700, () => {
      ui.setPlan(PLAN);
      ui.addThought(
        "plan",
        "Plan validé : 3 actions, 24 étapes, toutes dans l'espace de travail.",
        "ok"
      );
      ui.addMessage("agent", "Je prépare les manipulations.");
    });

    // --- Exécution : cube bleu ---------------------------------------------
    after(600, () => {
      ui.setPhase("execute");
      ui.setSystem({ agent: "executing", robot: "moving" });
      ui.highlight("cube_blue_1");
      ui.addMessage("agent", "Déplacement du cube bleu en cours.", "progress");
      ui.addThought("execute", "Approche de <code>cube_blue_1</code> par le dessus.");
    });
    pickAndPlace(0, 0.36, -0.31);
    after(300, () => {
      ui.completeAction(0);
      ui.addThought("verify", "cube_blue_1 détecté sur platform_blue.", "ok");
    });

    // --- Exécution : cube rouge, avec un échec puis une reprise ------------
    after(400, () => {
      ui.setActiveAction(1, "approach_object");
      ui.highlight("cube_red_1");
      ui.setJoints(pose(-0.54, "high", GRIPPER_CLOSED));
      ui.addMessage("agent", "Déplacement du cube rouge en cours.", "progress");
    });
    after(700, () => {
      ui.addThought(
        "execute",
        "MoveIt failed sur l'approche : nouvelle tentative avec une approche plus haute.",
        "error"
      );
      ui.setSystem({ robot: "error" });
      ui.setJoints(pose(-0.54, "home", GRIPPER_CLOSED));
    });
    after(900, () => {
      ui.setSystem({ robot: "moving" });
      ui.addThought("execute", "Nouvelle approche réussie.", "ok");
    });
    pickAndPlace(1, -0.54, -0.71);
    after(300, () => {
      ui.completeAction(1);
      ui.addThought("verify", "cube_red_1 détecté sur platform_red.", "ok");
    });

    // --- Exécution : cube jaune --------------------------------------------
    after(400, () => {
      ui.highlight("cube_yellow_1");
      ui.addMessage("agent", "Déplacement du cube jaune en cours.", "progress");
    });
    pickAndPlace(2, -0.21, 0.39);
    after(300, () => {
      ui.completeAction(2);
      ui.addThought("verify", "cube_yellow_1 détecté sur platform_yellow.", "ok");
    });

    // --- Vérification ------------------------------------------------------
    after(400, () => {
      ui.setPhase("verify");
      ui.highlight(null);
      ui.setSystem({ agent: "verifying", robot: "moving" });
      ui.setJoints(JOINTS);
      ui.addThought("verify", "Retour en position repos, nouvelle capture de la scène.");
    });

    after(1000, () => {
      ui.setPhase("done");
      ui.setSystem({ agent: "done", robot: "idle", vision: "ready" });
      ui.addThought("verify", "3 cubes sur le plateau de leur couleur.", "ok");
      ui.setResult({
        status: "success",
        attempts: 4,
        last_error: null,
        explanation: "Les 3 cubes sont sur le plateau de leur couleur. "
          + "Une reprise sur cube_red_1 après un échec MoveIt.",
      });
      ui.addMessage("agent", "Mission terminée : les 3 cubes sont rangés, vérification faite.");
    });

    return steps;
  }

  return { SCENARIOS, SCENE, PLAN, JOINTS, DEMO };
})();
