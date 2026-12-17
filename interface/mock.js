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
     Commandes du robot (valeurs de config/settings.py)
     ========================================================================= */

  // Approximation de la posture de repos pour la démo, basée sur SAFE_Z.
  const HOME_Z = 0.22;
  const APPROACH_Z = 0.12;
  const PLACE_Z = 0.045;
  const GRASP_Z = { small: 0.035, large: 0.06 };
  const GRIPPER_OPEN_DEG = 60;
  const GRIPPER_GRASP_DEG = 20;

  // Retour en position repos par move_joints (degrés, hors pince).
  const HOME_JOINTS_DEG = {
    shoulder_pan: 0,
    shoulder_lift: Math.round((ARM.home.shoulder_lift * 180) / Math.PI),
    elbow_flex: Math.round((ARM.home.elbow_flex * 180) / Math.PI),
    wrist_flex: Math.round((ARM.home.wrist_flex * 180) / Math.PI),
  };

  function findById(items, id) {
    return items.find((item) => item.id === id);
  }

  // Arguments d'un move_pose au-dessus d'une position de la scène.
  function above(position, z) {
    return { x: position.x, y: position.y, z };
  }

  /* =========================================================================
     Démos scénarisées S1, S3 et S9.
     Chaque entrée : [délai en ms depuis le début, action à jouer].
     Le journal ne reçoit que des événements structurés (AgentUI.logEvent).
     ========================================================================= */

  // Durée simulée d'une commande, puis pause avant la suivante.
  const COMMAND_MS = 450;
  const BETWEEN_COMMANDS_MS = 250;

  // Programme chaque étape après la précédente, en cumulant les délais.
  function timeline() {
    const steps = [];
    let clock = 0;
    function after(delayMs, run) {
      clock += delayMs;
      steps.push([clock, run]);
    }
    return { steps, after };
  }

  function askWhichCube(ui, scene, playDemo) {
    const options = [
      { label: "Le cube de gauche", object_id: scene.objects[0].id },
      { label: "Le cube de droite", object_id: scene.objects[1].id },
    ];

    function choose(answer) {
      const left = /\b(gauche|premier|1)\b/i.test(answer);
      const right = /\b(droite|deuxième|deuxieme|second|2)\b/i.test(answer);
      if (left === right) {
        ui.awaitClarification("Précisez un seul cube : « gauche » ou « droite » ?", choose, options);
        return;
      }

      const side = right ? "droite" : "gauche";
      ui.setSimulation(`Cube de ${side} choisi`);
      ui.addMessage("agent", `Je prends le cube de ${side}.`);
      playDemo(execution(ui, scene, scene.objects[right ? 1 : 0]));
    }

    ui.awaitClarification("Quel cube bleu dois-je déposer sur le plateau ?", choose, options);
  }

  function DEMO(ui, scenarioId = "S3", playDemo) {
    const simple = scenarioId === "S1" || scenarioId === "S9";
    const scenario = findById(SCENARIOS, simple ? scenarioId : "S3");
    const scene = simple ? {
      objects: [findById(SCENE.objects, "cube_blue_1")],
      platforms: [findById(SCENE.platforms, "platform_blue")],
    } : SCENE;
    if (scenario.id === "S9") {
      // Espacer les deux cubes et le plateau pour lire les étiquettes.
      scene.objects[0] = { ...scene.objects[0], pixel: { u: 230, v: 280 } };
      scene.objects.push({ ...findById(SCENE.objects, "cube_blue_2"), pixel: { u: 600, v: 280 } });
      scene.platforms[0] = { ...scene.platforms[0], pixel: { u: 980, v: 185 } };
    }

    const intro = timeline();
    const { steps, after } = intro;

    after(0, () => {
      ui.reset();
      ui.setMission(scenario.id);
      if (simple) ui.setSimulation("Observation de la scène");
      ui.setSystem({ agent: "idle", robot: "idle" });
      ui.setJoints(JOINTS, HOME_Z);
    });

    after(400, () => {
      ui.addMessage("user", scenario.prompt);
    });

    // --- Compréhension -----------------------------------------------------
    after(400, () => {
      ui.setPhase("understand");
      ui.setSystem({ agent: "thinking" });
    });

    // --- Perception --------------------------------------------------------
    after(1200, () => {
      ui.setPhase("perceive");
      ui.setSystem({ vision: "busy" });
    });

    after(900, () => {
      ui.setScene(scene);
      if (scenario.id === "S9") {
        ui.setSimulation("Deux cubes bleus détectés");
        askWhichCube(ui, scene, playDemo);
        return;
      }
      ui.addMessage("agent", simple
        ? "Je vois un cube bleu à gauche et un plateau bleu à droite."
        : "J'ai identifié les cubes et les zones de dépôt.");
    });

    // En S9, seule la réponse programme la suite.
    if (scenario.id === "S9") return steps;
    return execution(ui, scene, simple ? scene.objects[0] : null, intro);
  }

  function execution(ui, scene, selectedObject, { steps, after } = timeline()) {
    const simple = Boolean(selectedObject);
    const plan = simple
      ? { actions: [{ ...PLAN.actions[0], object_id: selectedObject.id }] }
      : PLAN;
    let commandCount = 0;
    let currentZ = HOME_Z;

    // Envoie une commande (et la posture affichée), puis son résultat.
    // error : error_message simulé ; absent = succès.
    function send({ action, step, tool, args, joints, error, onStart, onSuccess, duration = COMMAND_MS }) {
      const id = `cmd_${++commandCount}`;
      after(BETWEEN_COMMANDS_MS, () => {
        if (step) ui.setActiveAction(action, step);
        if (!error) {
          if (tool === "move_pose") currentZ = args.z;
          if (tool === "move_joints") currentZ = HOME_Z;
          ui.setJoints(joints, currentZ);
        }
        ui.logEvent({ type: "command", id, action, step, tool, args });
        if (onStart) onStart();
      });
      after(duration, () => {
        const result = error
          ? { success: false, error_message: error }
          : { success: true };
        ui.logEvent({ type: "command_result", command_id: id, ...result });
        if (!error && onSuccess) onSuccess();
      });
    }

    function decide(action, objectId, destinationId, reason, attempt = 1) {
      ui.logEvent({
        type: "plan",
        action,
        object_id: objectId,
        destination_id: destinationId,
        reason,
        attempt,
      });
    }

    // Un pick and place complet : 9 commandes, puis la vérification.
    // pans : orientation de la base vers l'objet puis vers le plateau.
    function pickAndPlace(action, pans, approachZ = APPROACH_Z) {
      const { object_id: objectId, destination_id: destinationId } = plan.actions[action];
      const object = findById(scene.objects, objectId);
      const target = object.position;
      const platform = findById(scene.platforms, destinationId);
      const drop = platform.position;
      const [objectPan, dropPan] = pans;
      const transferMs = simple ? 1800 : COMMAND_MS;
      const grasp = { action, tool: "move_gripper" };
      const move = { action, tool: "move_pose" };

      send({ ...move, step: "approach_object", args: above(target, approachZ),
        joints: pose(objectPan, "high", GRIPPER_CLOSED, 0.2) });
      send({ ...grasp, step: "open_gripper", args: { gripper: GRIPPER_OPEN_DEG },
        joints: pose(objectPan, "high", GRIPPER_OPEN, 0.2) });
      send({ ...move, step: "grasp_object", args: above(target, GRASP_Z[object.size]),
        joints: pose(objectPan, "low", GRIPPER_OPEN, 0.2) });
      send({ ...grasp, step: "grasp_object", args: { gripper: GRIPPER_GRASP_DEG },
        joints: pose(objectPan, "low", GRIPPER_CLOSED, 0.2) });
      send({ ...move, step: "lift_object", args: above(target, approachZ),
        joints: pose(objectPan, "high", GRIPPER_CLOSED),
        onStart: () => {
          if (simple) ui.setSimulation("Je soulève le cube bleu.");
        } });
      send({ ...move, step: "move_to_destination", args: above(drop, approachZ),
        joints: pose(dropPan, "high", GRIPPER_CLOSED),
        duration: transferMs,
        onStart: () => {
          if (!simple) return;
          ui.setSimulation("Je déplace le cube vers le plateau bleu.");
          ui.moveHighlight(platform.pixel, transferMs);
          ui.addMessage("agent", "Cube saisi. Je le transporte jusqu’au plateau bleu.", "progress");
        } });
      send({ ...move, step: "lower_object", args: above(drop, PLACE_Z),
        joints: pose(dropPan, "low", GRIPPER_CLOSED) });
      send({ ...grasp, step: "release_object", args: { gripper: GRIPPER_OPEN_DEG },
        joints: pose(dropPan, "low", GRIPPER_OPEN),
        onSuccess: () => {
          if (!simple) return;
          const placed = { ...object, pixel: platform.pixel, position: above(drop, target.z) };
          const objects = scene.objects.map((item) => item.id === objectId ? placed : item);
          ui.setScene({ ...scene, objects });
          ui.highlight(null);
          ui.setSimulation("Cube déposé sur le plateau bleu.");
          ui.addMessage("agent", "J’ai ouvert la pince et déposé le cube.", "progress");
        } });
      send({ ...move, step: "verify_result", args: above(drop, approachZ),
        joints: pose(dropPan, "high", GRIPPER_CLOSED) });

      if (simple) {
        after(400, () => {
          ui.completeAction(action);
          ui.setPhase("verify");
          ui.setSystem({ agent: "verifying" });
          ui.setSimulation("Je vérifie la position du cube.");
        });
        send({ tool: "move_joints", args: HOME_JOINTS_DEG, joints: JOINTS });
      }

      after(simple ? 1200 : 400, () => {
        if (!simple) ui.completeAction(action);
        ui.logEvent({
          type: "verification",
          action,
          check: "object_on_platform",
          object_id: objectId,
          expected: destinationId,
          observed: destinationId,
          ok: true,
        });
      });
    }

    // --- Planification -----------------------------------------------------
    after(900, () => {
      ui.setPhase("plan");
    });

    after(800, () => {
      ui.setPlan(plan);
      if (simple) {
        ui.highlight(selectedObject.id);
        ui.setSimulation("Cube bleu sélectionné");
        const reason = scene.objects.length > 1 ? "clarification" : "instruction";
        decide(0, selectedObject.id, "platform_blue", reason);
      } else {
        ui.addMessage("agent", "Je prépare les manipulations.");
      }
    });

    // --- Exécution : cube bleu ---------------------------------------------
    after(simple ? 1600 : 600, () => {
      ui.setPhase("execute");
      ui.setSystem({ agent: "executing", robot: "moving" });
      if (simple) {
        ui.setSimulation("Je saisis le cube bleu.");
        return;
      }
      ui.highlight("cube_blue_1");
      ui.addMessage("agent", "Déplacement du cube bleu en cours.", "progress");
      decide(0, "cube_blue_1", "platform_blue", "same_color");
    });
    pickAndPlace(0, [selectedObject?.id === "cube_blue_2" ? 0.08 : 0.36, -0.31]);

    if (simple) {
      after(500, () => {
        ui.setPhase("done");
        ui.setSystem({ agent: "done", robot: "idle" });
        ui.setSimulation("Position vérifiée ✓");
        ui.setResult({
          status: "success",
          attempts: 1,
          last_error: null,
          explanation: "Le cube bleu est bien sur le plateau bleu.",
        });
        ui.addMessage("agent", "Vérification terminée. Le cube bleu est sur le plateau bleu.");
      });
      return steps;
    }

    // --- Exécution : cube rouge, avec un échec puis une reprise ------------
    after(400, () => {
      ui.highlight("cube_red_1");
      ui.addMessage("agent", "Déplacement du cube rouge en cours.", "progress");
      decide(1, "cube_red_1", "platform_red", "same_color");
    });
    send({
      action: 1,
      step: "approach_object",
      tool: "move_pose",
      args: above(findById(SCENE.objects, "cube_red_1").position, APPROACH_Z),
      joints: pose(-0.54, "high", GRIPPER_CLOSED),
      error: "MoveIt: no motion plan found",
    });
    after(100, () => {
      ui.setSystem({ robot: "error" });
      currentZ = HOME_Z;
      ui.setJoints(pose(-0.54, "home", GRIPPER_CLOSED), currentZ);
    });
    after(900, () => {
      ui.setSystem({ robot: "moving" });
      decide(1, "cube_red_1", "platform_red", "retry_higher_approach", 2);
    });
    pickAndPlace(1, [-0.54, -0.71], 0.15);

    // --- Exécution : cube jaune --------------------------------------------
    after(400, () => {
      ui.highlight("cube_yellow_1");
      ui.addMessage("agent", "Déplacement du cube jaune en cours.", "progress");
      decide(2, "cube_yellow_1", "platform_yellow", "same_color");
    });
    pickAndPlace(2, [-0.21, 0.39]);

    // --- Vérification ------------------------------------------------------
    after(400, () => {
      ui.setPhase("verify");
      ui.highlight(null);
      ui.setSystem({ agent: "verifying" });
    });
    send({ tool: "move_joints", args: HOME_JOINTS_DEG, joints: JOINTS });

    after(800, () => {
      ui.setPhase("done");
      ui.setSystem({ agent: "done", robot: "idle", vision: "ready" });
      ui.logEvent({ type: "verification", check: "cubes_sorted", expected: 3, observed: 3, ok: true });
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

  return { SCENARIOS, SCENE, PLAN, JOINTS, HOME_Z, DEMO };
})();
