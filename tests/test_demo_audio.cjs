const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
let source = fs.readFileSync("generhero/web/static/demo.js", "utf8");
source = source.replace("return { load };", `return { load, test: {
  setup() { mode = "play"; inst = "guitar"; playing = true;
    wa.ctx = { currentTime: 1 }; wa.gain = { gain: {
      value: 1, cancelScheduledValues() {}, setValueAtTime() {},
      setTargetAtTime(v) { this.target = v; }
    }};
  }, registerHit, breakStreak, target() { return wa.gain.gain.target; },
  async interruptedLoad() {
    let finish;
    const pending = new Promise(resolve => { finish = resolve; });
    sources = { instruments: ["guitar"], fetch: () => pending, stem: () => "s", backing: () => "b" };
    wa.ctx = { decodeAudioData(_data, ok) { ok({duration: 10}); } };
    wa.key = undefined; wa.loading = false; wa.player = wa.backing = null;
    audio = { getAttribute() { return null; }, pause() {} };
    inst = "guitar";
    const load = prepareAudio();
    inst = "vocals";
    await prepareAudio();
    finish({ok: true, arrayBuffer: async () => new ArrayBuffer(0)});
    await load;
    return wa.loading;
  },
  pausedInput() {
    playing = false; mode = "play"; inst = "guitar"; hits = 0;
    notes = [{t: 0, lanes: [0]}]; held.clear();
    onKey({target: {matches: () => false}, code: "KeyA", preventDefault() {}, repeat: false});
    return hits;
  },
  emptyChart() {
    pv = {tracks: {}}; inst = null; sources = null;
    wa.key = null; playing = false;
    select();
    return notes.length;
  }
}};`);
const elements = { "#step-result": {classList: {contains: () => false}},
  "#d-play": {}, "#d-audio-mode": {}, "#d-keys": {}, "#d-latency": {value: 0} };
const sandbox = { document: { addEventListener() {}, querySelector: s => elements[s] }, console, performance: {now: () => 0} };
vm.runInNewContext(source + "\nthis.demo = Demo;", sandbox);
const t = sandbox.demo.test;
t.setup();
t.breakStreak();
assert.equal(t.target(), 0, "fallar silencia el stem");
t.registerHit({sp: false});
assert.equal(t.target(), 1, "acertar recupera el stem original");
(async () => {
  assert.equal(await t.interruptedLoad(), false, "cambiar a voz cancela la carga pendiente");
  assert.equal(t.pausedInput(), 0, "no se puntúa durante la pausa");
  assert.equal(t.emptyChart(), 0, "un chart sin partes se muestra sin error");
  console.log("Demo: audio, carga interrumpida y pausa");
})().catch(e => { console.error(e); process.exitCode = 1; });
