const fs = require("fs");
const vm = require("vm");

const [manifestPath, outputPath] = process.argv.slice(2);
if (!manifestPath || !outputPath) {
  console.error("Usage: node scripts/run_js_analyzer.cjs manifest.json predictions.json");
  process.exit(2);
}

// The Python preparation step writes mono, 16-bit PCM WAV files.
function readPcm16Wav(path) {
  const bytes = fs.readFileSync(path);
  if (bytes.toString("ascii", 0, 4) !== "RIFF" ||
      bytes.toString("ascii", 8, 12) !== "WAVE") {
    throw new Error("Not a RIFF/WAVE file: " + path);
  }
  let offset = 12, format = null, dataOffset = -1, dataSize = 0;
  while (offset + 8 <= bytes.length) {
    const id = bytes.toString("ascii", offset, offset + 4);
    const size = bytes.readUInt32LE(offset + 4);
    const body = offset + 8;
    if (id === "fmt ") format = {
      code: bytes.readUInt16LE(body),
      channels: bytes.readUInt16LE(body + 2),
      sampleRate: bytes.readUInt32LE(body + 4),
      bits: bytes.readUInt16LE(body + 14)
    };
    if (id === "data") { dataOffset = body; dataSize = size; break; }
    offset = body + size + (size % 2);
  }
  if (!format || dataOffset < 0 || format.code !== 1 || format.bits !== 16) {
    throw new Error("Only PCM16 WAV is supported: " + path);
  }
  const count = Math.floor(dataSize / 2);
  const mono = new Float32Array(count);
  for (let i = 0; i < count; i++) mono[i] = bytes.readInt16LE(dataOffset + i * 2) / 32768;
  return {
    numberOfChannels: 1,
    length: mono.length,
    sampleRate: format.sampleRate,
    getChannelData() { return mono; }
  };
}

const stubElement = {
  addEventListener() {}, replaceChildren() {}, appendChild() {},
  classList: { add() {}, remove() {} }, set textContent(_) {},
  set disabled(_) {}, get disabled() { return false; }
};
const mediaQuery = { matches: false, addEventListener() {}, addListener() {} };
const sandbox = {
  console, Float32Array, Uint8Array, Array, Map, Math, Number, String, Object,
  Set, RegExp, Promise, Blob: globalThis.Blob, File: globalThis.File,
  document: {
    getElementById() { return stubElement; },
    querySelectorAll() { return []; },
    createElement() { return { ...stubElement, append() {}, setAttribute() {} }; }
  },
  window: { matchMedia() { return mediaQuery; } },
  navigator: {},
  MediaRecorder: undefined
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync("js/chordDetector.js", "utf8"), sandbox, { filename: "js/chordDetector.js" });
let analyzer = fs.readFileSync("js/audioAnalyzer.js", "utf8");
analyzer += "\nglobalThis.__analyzeAudioBuffer = analyzeAudioBuffer;";
vm.runInContext(analyzer, sandbox, { filename: "js/audioAnalyzer.js" });

const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
const output = {};
for (let i = 0; i < manifest.length; i++) {
  const item = manifest[i];
  const buffer = readPcm16Wav(item.path);
  const groups = sandbox.__analyzeAudioBuffer(buffer);
  output[String(item.id)] = groups.map(g => ({ name: g.name, start: g.start, end: g.end }));
  if ((i + 1) % 25 === 0) console.log(`Analyzed ${i + 1}/${manifest.length} captures`);
}
fs.writeFileSync(outputPath, JSON.stringify(output));
