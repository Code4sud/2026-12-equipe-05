import { $, escapeHtml } from "../utils.js";

// Libellés des articulations du SO-101.
const JOINT_FR = {
  shoulder_pan: "Épaule · rotation",
  shoulder_lift: "Épaule · levée",
  elbow_flex: "Coude",
  wrist_flex: "Poignet · flexion",
  wrist_roll: "Poignet · rotation",
  gripper: "Pince · ouverture",
};

// Durée du glissement d'une position d'articulation à la suivante.
const JOINT_TWEEN_MS = 650;

const shownJoints = {}; // nom → valeur affichée (radians)
let jointFrame = null;
let shownHeight = null;
const heightFormat = new Intl.NumberFormat("fr-FR", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

function jointPercent(joint, value) {
  const percent = ((value - joint.min) / (joint.max - joint.min)) * 100;
  return Math.min(100, Math.max(0, percent));
}

function renderJointRows(joints) {
  $("#joints").innerHTML = joints.map((joint) => `
    <li data-joint="${escapeHtml(joint.name)}">
      <span class="name">${escapeHtml(JOINT_FR[joint.name] || joint.name)}</span>
      <span class="bar"><span class="fill"></span><span class="knob"></span></span>
      <span class="meta"></span>
    </li>`).join("");
}

// Barre remplie depuis le zéro de l'articulation jusqu'à la valeur.
function drawJoint(joint, value) {
  const row = $(`#joints [data-joint="${joint.name}"]`);
  if (!row) return;

  const percent = jointPercent(joint, value);
  const zero = jointPercent(joint, 0);
  const fill = row.querySelector(".fill");
  fill.style.left = `${Math.min(zero, percent)}%`;
  fill.style.width = `${Math.abs(percent - zero)}%`;
  row.querySelector(".knob").style.left = `${percent}%`;

  const degrees = Math.round((value * 180) / Math.PI);
  row.querySelector(".meta").textContent = `${degrees}°`;
}

// joints : [{ name, value, min, max }], valeurs en radians.
// z : altitude de la pointe en mètres dans base_link (table à −0,02 m).
export function setJoints(joints, z = null) {
  const height = Number.isFinite(z) ? (z + 0.02) * 100 : null;
  const fromHeight = shownHeight ?? height;
  const meter = $("#height-meter");
  const motion = $("#height-motion");
  const label = $("#height-value");
  meter.hidden = height === null;
  if (height === null) {
    shownHeight = null;
    label.textContent = "—";
    motion.textContent = "";
  } else {
    motion.textContent = height > fromHeight ? "↑ Montée" : height < fromHeight ? "↓ Descente" : "Stable";
  }

  if (joints.length === 0) {
    $("#joints").innerHTML = '<li class="name">Articulations inconnues</li>';
  }
  const knownRows = $("#joints").querySelectorAll("[data-joint]").length === joints.length
    && joints.every((joint) => $(`#joints [data-joint="${joint.name}"]`));
  if (!knownRows) renderJointRows(joints);

  const start = Object.fromEntries(
    joints.map((joint) => [joint.name, shownJoints[joint.name] ?? joint.value])
  );
  const startedAt = performance.now();

  cancelAnimationFrame(jointFrame);

  function frame(now) {
    const t = Math.min(1, (now - startedAt) / JOINT_TWEEN_MS);
    const eased = 1 - (1 - t) ** 3;

    if (height !== null) {
      shownHeight = fromHeight + (height - fromHeight) * eased;
      label.textContent = heightFormat.format(shownHeight) + " cm";
      meter.value = shownHeight;
      if (t === 1) motion.textContent = "Stable";
    }

    joints.forEach((joint) => {
      const from = start[joint.name];
      const value = from + (joint.value - from) * eased;
      shownJoints[joint.name] = value;
      drawJoint(joint, value);
    });

    if (t < 1) jointFrame = requestAnimationFrame(frame);
  }

  jointFrame = requestAnimationFrame(frame);
}
