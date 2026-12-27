// How speech-like each 32 ms of a track is (the desktop's worker.speech_probability): Silero VAD (MIT,
// models/silero_vad.onnx) on 16 kHz audio, 512 samples a frame with the 64 before it as context, state carried on.
// Messages in:  {type: "speech", samples: Float32Array (mono, 16000 Hz)}
// Messages out: {type: "progress", fraction} | {type: "done", speech: Float32Array} | {type: "error", text}
const ORT_URL = "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.31.1/dist/ort.webgpu.min.mjs";
let ort = null, session = null;

self.onmessage = async (e) => {
  const m = e.data;
  if (m.type !== "speech") return;
  try {
    if (!session) {
      ort = await import(ORT_URL);
      ort.env.wasm.numThreads = 1;
      session = await ort.InferenceSession.create("../models/silero_vad.onnx", { executionProviders: ["wasm"] });
    }
    const voice = m.samples, frames = Math.max(0, Math.floor((voice.length - 512) / 512) + 1);
    const out = new Float32Array(frames);
    let state = new ort.Tensor("float32", new Float32Array(2 * 128), [2, 1, 128]);
    const sr = new ort.Tensor("int64", BigInt64Array.from([16000n]), []);
    let context = new Float32Array(64);
    for (let k = 0; k < frames; k++) {
      const frame = new Float32Array(576);
      frame.set(context, 0);
      frame.set(voice.subarray(k * 512, k * 512 + 512), 64);
      const r = await session.run({ input: new ort.Tensor("float32", frame, [1, 576]), state, sr });
      out[k] = r.output.data[0];
      state = r.stateN;
      context = frame.slice(512);
      if (k % 500 === 499) self.postMessage({ type: "progress", fraction: (k + 1) / frames });
    }
    self.postMessage({ type: "done", speech: out }, [out.buffer]);
  } catch (error) {
    self.postMessage({ type: "error", text: String(error && error.message || error) });
  }
};
