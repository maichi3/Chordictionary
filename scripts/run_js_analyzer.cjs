const fs = require("fs");
const vm = require("vm");
const WavDecoder = require("wav-decoder");

const [manifestPath, outputPath] = process.argv.slice(2);
if (!manifestPath || !outputPath) {
  console.error("Usage: node scripts/run_js_analyzer.cjs manifest.json predictions.json");
  process.exit(2);
}
const stubElement = {
  addEventListener() {}, replaceChildren() {}, appendChild() {},
  classList: { add() {}, remove() {} }, set textContent(_) {},
  set disabled(_) {}, get disabled() { return false; }
};
const mediaQuery = { matches: false, addEventListener() {}, addListener() {} };
const sandbox = {
  console, Float32Array, Uint8Array, Array, Map, Math, Number, String, Object,
  Set, RegExp, Promise, Blob, File,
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

(async () => {
  const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
  const output = {};
  for (let i = 0; i < manifest.length; i++) {
    const item = manifest[i];
    const wav = await WavDecoder.decode(fs.readFileSync(item.path));
    const buffer = {
      numberOfChannels: wav.channelData.length,
      length: wav.channelData[0].length,
      sampleRate: wav.sampleRate,
      getChannelData(channel) { return wav.channelData[channel]; }
    };
    const groups = sandbox.__analyzeAudioBuffer(buffer);
    output[String(item.id)] = groups.map(g => ({ name: g.name, start: g.start, end: g.end }));
    if ((i + 1) % 25 === 0) console.log(`Analyzed ${i + 1}/${manifest.length} captures`);
  }
  fs.writeFileSync(outputPath, JSON.stringify(output));
})().catch(error => { console.error(error); process.exit(1); });
