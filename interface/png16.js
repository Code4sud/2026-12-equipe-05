/* Décodeur minimal du PNG de profondeur (/image/top/depth) :
   niveaux de gris 16 bits, non entrelacé. Pas de bibliothèque : la
   décompression passe par DecompressionStream, natif dans le navigateur.
   Le navigateur ne sait pas lire ce format au-delà de 8 bits (<img>, canvas),
   d'où ce décodage manuel pour garder les millimètres. */

const SIGNATURE = [137, 80, 78, 71, 13, 10, 26, 10];
const BYTES_PER_PIXEL = 2;

// ArrayBuffer d'un PNG → { width, height, data: Uint16Array }, ligne par ligne.
export async function decodeDepthPng(buffer) {
  const bytes = new Uint8Array(buffer);
  const view = new DataView(buffer);
  if (!SIGNATURE.every((byte, i) => bytes[i] === byte)) throw new Error("Réponse non PNG");

  let width = 0;
  let height = 0;
  const compressed = [];
  for (let offset = 8; offset + 12 <= bytes.length;) {
    const length = view.getUint32(offset);
    const type = String.fromCharCode(...bytes.subarray(offset + 4, offset + 8));
    const body = bytes.subarray(offset + 8, offset + 8 + length);
    if (type === "IHDR") {
      width = view.getUint32(offset + 8);
      height = view.getUint32(offset + 12);
      const [bitDepth, colorType, , , interlace] = body.subarray(8, 13);
      if (bitDepth !== 16 || colorType !== 0 || interlace !== 0) {
        throw new Error(`PNG non pris en charge (${bitDepth} bits, type ${colorType}, entrelacement ${interlace})`);
      }
    } else if (type === "IDAT") {
      compressed.push(body);
    } else if (type === "IEND") {
      break;
    }
    offset += 12 + length;
  }
  if (!width || !height || !compressed.length) throw new Error("PNG incomplet");

  const stream = new Blob(compressed).stream().pipeThrough(new DecompressionStream("deflate"));
  const raw = new Uint8Array(await new Response(stream).arrayBuffer());
  const stride = width * BYTES_PER_PIXEL;
  if (raw.length < (stride + 1) * height) throw new Error("PNG tronqué");

  const data = new Uint16Array(width * height);
  let previous = new Uint8Array(stride);
  let line = new Uint8Array(stride);
  for (let y = 0; y < height; y++) {
    const start = y * (stride + 1);
    const filter = raw[start];
    const source = raw.subarray(start + 1, start + 1 + stride);
    unfilter(filter, source, line, previous);
    for (let x = 0, i = y * width; x < width; x++, i++) {
      data[i] = (line[2 * x] << 8) | line[2 * x + 1]; // PNG : octet de poids fort d'abord
    }
    [previous, line] = [line, previous];
  }
  return { width, height, data };
}

// Annule le filtre PNG d'une ligne (spécification PNG, section 9).
function unfilter(filter, source, line, previous) {
  const bpp = BYTES_PER_PIXEL;
  for (let i = 0; i < source.length; i++) {
    const left = i >= bpp ? line[i - bpp] : 0;
    const up = previous[i];
    const upLeft = i >= bpp ? previous[i - bpp] : 0;
    let predictor;
    switch (filter) {
      case 0: predictor = 0; break;
      case 1: predictor = left; break;
      case 2: predictor = up; break;
      case 3: predictor = (left + up) >> 1; break;
      case 4: predictor = paeth(left, up, upLeft); break;
      default: throw new Error(`Filtre PNG inconnu : ${filter}`);
    }
    line[i] = (source[i] + predictor) & 0xff;
  }
}

function paeth(a, b, c) {
  const p = a + b - c;
  const pa = Math.abs(p - a);
  const pb = Math.abs(p - b);
  const pc = Math.abs(p - c);
  if (pa <= pb && pa <= pc) return a;
  return pb <= pc ? b : c;
}
