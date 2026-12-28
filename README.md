# musicgen-acemusic

A curated web interface for [acemusic.cpp](https://github.com/ServeurpersoCom/acemusic.cpp):
Flask + subprocess to the native tools, with granular control that is useful but
not overwhelming.

It drives acemusic's CLI:

- `am-synth` — full pipeline (plan → score → music codes → DiT → audio decoder)
  from a request JSON to stereo audio (+ replay json).
- `am-transcribe` — audio → ABC score, used for the cover flow.

## What it exposes

- **Up front:** caption, lyrics, bpm, duration, key, metre, seed, batch sizes.
- **Advanced (collapsed):** sampler (ab3/euler), flow-matching steps, redo,
  streaming mode, output format / MP3 bitrate, the three per-stage sampling
  recipes (plan / ABC / music), the plan & score override editors, model-path
  overrides, and low-vram / flash-attention / F16-clamp toggles, plus two CUDA
  backend knobs for unstable GPUs (below).

Covers: upload a recording → `am-transcribe` produces an ABC score → paste it
into the score field with new lyrics/caption → generate. This is a
score-based reperformance (acemusic has no reference-timbre cover or repaint).

## Layout

```
musicgen-acemusic/
  app.py            Flask app
  config.py         model paths (env-overridable)
  requirements.txt
  bin/              put am-synth / am-transcribe here
  models/           put the GGUFs here
  generation/       request json, audio, scores land here (created at runtime)
  templates/        index.html
```

## Setup (on the target machine)

Clone [acemusic.cpp](https://github.com/ServeurpersoCom/acemusic.cpp), build it,
and copy the tools into `bin/`:

1. **Build and copy the tools:**
   ```
   cp build/am-synth      bin/
   cp build/am-transcribe bin/
   ```
2. **Add models** to `models/` (see `models/README.md`, and the acemusic.cpp
   "Download models" section for where the GGUFs come from). Names are configurable
   via env vars if they differ:
   ```
   export ACEMUSIC_LM=/opt/models/...-lm-Q8_0.gguf
   export ACEMUSIC_DIT=/opt/models/...-dit-Q8_0.gguf
   export ACEMUSIC_DECODER=/opt/models/...-decoder-F32.gguf
   export ACEMUSIC_TRANSCRIBER=/opt/models/SheetSage2-Q8_0.gguf
   ```
3. **Install deps and run:**
   ```
   pip install -r requirements.txt
   python app.py            # http://0.0.0.0:3006
   ```
   Then open http://localhost:3006.

Logs go to the console (timestamped, level INFO): startup wiring with any
missing binaries/models, then one line per request (caption, sampler/steps/format,
resolved models), the am-synth/am-transcribe result, and completion. Under systemd
this is what `systemctl status musicgen-acemusic` and `journalctl -u
musicgen-acemusic -f` show — so a missing model or failed synthesis surfaces there.

Point the model paths at whatever GGUFs that machine has — either via the env
vars above or the per-request overrides in Advanced > Model paths.

## GPU / backend knobs

Two Advanced toggles control how `am-synth` uses the GPU. They are read inside
the acemusic.cpp backend at startup, so this interface exposes them as GUI
toggles that set environment variables for the `am-synth` process (not CLI
flags):

- **disable CUDA graphs** — sets `GGML_CUDA_DISABLE_GRAPHS=1`. Use this if you
  get intermittent failures such as `cublasGemmEx ... the function failed to
  launch on the GPU`, or if a run starts and never finishes. It uses direct
  kernel launches instead of a captured graph, so a generation will take
  somewhat longer.
- **force F32 cublas compute** — sets `GGML_CUDA_CUBLAS_COMPUTE_TYPE=f32`. An
  alternative that keeps CUDA graphs enabled but routes the matmuls to the
  non-tensor-op FP32 path. Use this if you want to keep graphs for speed; it
  trades a little numeric precision for launch stability.

These were added for Jetson Orin (compute capability 8.7), where the bundled
cuBLAS can pick a tensor-op kernel that exceeds the backend's fixed 4 MB
workspace for certain sequence lengths, causing the intermittent launch failure
above. On stable desktop GPUs neither toggle is needed — leave both unchecked
for maximum speed and quality. If neither helps on a given machine, the issue
is in acemusic.cpp itself (its fixed workspace), which this interface cannot
change.

## API

- `POST /api/generate` — body is the flat form dict (or `{prompt, params}`).
  Returns `wav_url[]`, a zip `download_url`, and the request JSON.
- `POST /transcribe` — multipart `audio` (+ optional `melody_only`) → ABC score.
- `GET  /download/file?path=` / `GET /download/all?base=` — fetch artifacts.
- `GET  /props` — active model paths + output formats.


<img width="751" height="828" alt="image" src="https://github.com/user-attachments/assets/2972d820-0dcb-4100-b16c-5b68ba95245e" />



