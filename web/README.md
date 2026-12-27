# SlowDreamer for the web

The practice player in a web page: open a song or video (nothing is uploaded), slow it down without changing the
pitch, shift the key in half steps, loop and slide a selection, mark sections, zoom into the video, split the
instruments, and train with the Trainer (a tempo curve, steps or a steady rise, and every key).

## Run it on this computer

    python serve.py

then open http://localhost:8765 in Chrome or Edge.

## How it fits together

- `js/engine-worklet.js`: the sound engine in the browser's audio thread, the same phase vocoder as the desktop
  app (`src/core/audio_engine.py`). The Trainer's next tempo and key go in as the loop starts again.
- `js/waveform.js`, `js/video.js`, `js/trainer.js`: the waveform, the video zoom and the Trainer, with the
  desktop app's rules.
- `js/split-worker.js` and `js/spectro.js`: splitting with Demucs's six-part model (htdemucs_6s) through
  onnxruntime-web (WebGPU when the browser has it, else the processor).
- `models/htdemucs_6s.onnx` holds the network **without its weights** (Meta gives no licence for them). Only when
  a player chooses to, the browser downloads Meta's own checkpoint through the site's `/meta/` pass-through,
  checks it is exactly Meta's file (SHA-256), keeps it in the browser's storage and fills the weights in.
  `tools/export_demucs.py` makes the model files; `models/htdemucs_6s.json` says where each weight sits in
  Meta's file.

Checked (12 Dec 2026): the spectrogram code matches Demucs to 1e-6; a 10-second split in the browser gives the
same loudness per part as the desktop splitter to four decimal places.

Hosting needs the two headers and the `/meta/` rewrite in `netlify.toml` (or the same on another host).
