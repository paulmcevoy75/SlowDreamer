# Third-party software

SlowDreamer includes these open source components. Their licence terms are in the folders distributed with the app.

| Component | Licence |
|---|---|
| Qt for Python (PySide6, shiboken6), Qt, Qt WebEngine | LGPL-3.0 |
| python-soxr | LGPL-2.1 or later |
| librosa, resampy | ISC |
| NumPy, SciPy, scikit-learn, soundfile, numba | BSD |
| llvmlite | BSD-style (check before release) |
| sounddevice, ONNX Runtime, pretty_midi, mir_eval, Demucs | MIT |
| Basic Pitch | Apache-2.0 |
| Silero VAD (speech detection) | MIT |
| Beat This! beat finder and its trained model (Foscarin, Schlüter, Widmer, JKU Linz, ISMIR 2024), rotary-embedding-torch, einops | MIT |
| Guitar note finder: trained on GuitarSet (Xi, Bittner, Pauwels, Ye, Bello, ISMIR 2018) | CC BY 4.0 |
| Jazz solo note finder: trained with the Weimar Jazz Database (Jazzomat Research Project, Hochschule für Musik Franz Liszt Weimar; Pfleiderer et al., 2017) | ODbL 1.0 (database); this finder is a Produced Work: "Contains information from the Weimar Jazz Database, which is made available under the Open Database License (ODbL)" |
| Bravura music font (Steinberg) | SIL Open Font License 1.1 (in `src/assets/Bravura-OFL.txt`) |
| Drum sounds for Play synth: Big Rusty Drums by Karoryfer Samples (github.com/sfzinstruments/karoryfer.big-rusty-drums) | CC0 1.0 (public domain); credited with thanks |
| PyTorch | BSD-style |
| certifi | MPL-2.0 |
| Anthropic and OpenAI Python libraries (the Split window's helper) | Apache-2.0 |
| keyring, httpx2, httpcore2, pydantic, anyio, jiter, sniffio, truststore, winrt and the small libraries they use | MIT, BSD, Apache-2.0 or PSF-2.0 (checked 27 Dec 2026) |

FFmpeg (GPL) is included in the Windows and Mac apps as a separate program (imageio-ffmpeg); a copy installed on the computer is used first. Its source is at https://ffmpeg.org.

The Demucs splitting models are not included: the app downloads them from Meta's own server the first time a track is split. The guitar and jazz note finders are small trained networks; no recordings are included.

The LGPL components are distributed as separate library files in the app's folder, so they can be replaced. Full licence texts go with each release; check this list against the final build.
