import { $ } from "../utils.js";

const figure = $('.camera[data-cam="depth"]');
const canvas = figure.querySelector("canvas");
const scale = figure.querySelector(".depth-scale");
const value = $("#depth-value");
let pixels = null;
let pointer = null;

// Palette proche → loin, identique à la légende CSS.
const colors = [[255, 223, 80], [39, 186, 166], [55, 55, 126]];

// Image déjà décodée, en millimètres, ligne par ligne. Zéro = mesure absente.
export function setDepth(frame) {
  if (!frame) {
    value.hidden = true;
    pixels = null;
    canvas.hidden = scale.hidden = true;
    figure.querySelector(".camera-empty").hidden = false;
    figure.dataset.status = "waiting";
    return;
  }
  const { width, height, data } = frame;
  if (!Number.isInteger(width) || !Number.isInteger(height) || width <= 0 || height <= 0 ||
      !(data instanceof Uint16Array) || data.length !== width * height) {
    throw new TypeError("Image de profondeur invalide");
  }

  let min = Infinity;
  let max = 0;
  for (const mm of data) {
    if (mm && mm < min) min = mm;
    if (mm > max) max = mm;
  }
  if (!max) return setDepth(null);

  if (canvas.width !== width) canvas.width = width;
  if (canvas.height !== height) canvas.height = height;
  const context = canvas.getContext("2d");
  const image = context.createImageData(width, height);
  for (let i = 0; i < data.length; i++) {
    if (!data[i]) continue;
    const t = 2 * (data[i] - min) / (max - min || 1);
    const start = t < 1 ? 0 : 1;
    for (let c = 0; c < 3; c++) {
      const a = colors[start][c];
      image.data[4 * i + c] = a + (colors[start + 1][c] - a) * (t - start);
    }
    image.data[4 * i + 3] = 255;
  }
  context.putImageData(image, 0, 0);
  pixels = data;
  figure.style.setProperty("--ar", width / height);
  figure.dataset.status = "ok";
  figure.querySelector(".camera-empty").hidden = true;
  scale.innerHTML = `<span>${min}</span><span>${max} mm</span>`;
  canvas.hidden = scale.hidden = false;
  if (pointer) showMeasurement(pointer);
}

function showMeasurement(event) {
  if (!pixels) return;
  const rect = canvas.getBoundingClientRect();
  const x = Math.floor((event.clientX - rect.left) * canvas.width / rect.width);
  const y = Math.floor((event.clientY - rect.top) * canvas.height / rect.height);
  const inside = x >= 0 && x < canvas.width && y >= 0 && y < canvas.height;
  value.hidden = !inside;
  if (inside) {
    const mm = pixels[y * canvas.width + x];
    value.textContent = mm ? `${mm} mm` : "Sans mesure";
  }
}

figure.addEventListener("pointermove", (event) => {
  pointer = event;
  showMeasurement(event);
});
figure.addEventListener("pointerleave", () => {
  pointer = null;
  value.hidden = true;
});
