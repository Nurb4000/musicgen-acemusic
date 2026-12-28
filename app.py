#!/usr/bin/env python3
"""musicgen-acemusic: a curated web interface for acemusic.cpp.

CLI-driven pattern: Flask + subprocess to the native tools, with granular
control that is useful but not overwhelming.

    am-synth      --lm/--dit/--decoder --request <json> [--out ...]  -> stereo audio + replay json
    am-transcribe --model --audio [--melody-only] [--out ...]        -> ABC score (for covers)

Design goal: expose enough granular control to be useful, but not overwhelm.
Basic prompt fields are up front; the per-stage sampling recipes, rendering
knobs and plan/score editors live in a collapsed Advanced section. Model paths
come from config.py (env-overridable) and can also be overridden per request in Advanced.

Routes:
    GET  /                    the interface
    POST /api/generate        JSON-driven generation (external clients + the form)
    POST /transcribe          upload audio -> ABC score (cover step 1)
    GET  /download/file?path= serve one generated file
    GET  /download/all?base=  zip of a generation's outputs
    POST /cleanup             remove generation artifacts
"""
import json
import logging
import os
import subprocess
import uuid
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_file
from werkzeug.utils import secure_filename

import config

config.GENERATION_DIR.mkdir(exist_ok=True)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s",
                    handlers=[logging.StreamHandler()])
logger = logging.getLogger(__name__)

app = Flask(__name__)
app.config["SECRET_KEY"] = "musicgen-acemusic_secret_key_12345"
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024  # long songs + transcribe audio


def log_startup():
    """Log what the server is wired to, and warn if binaries/models are missing.

    This is the console output systemd captures (systemctl status / journalctl),
    so it doubles as the first thing you see when debugging a deployed service.
    """
    logger.info("musicgen-acemusic starting")
    logger.info("  am-synth:      %s%s", config.BIN_DIR / "am-synth",
                " (missing)" if not (config.BIN_DIR / "am-synth").exists() else "")
    logger.info("  am-transcribe: %s%s", config.BIN_DIR / "am-transcribe",
                " (missing)" if not (config.BIN_DIR / "am-transcribe").exists() else "")
    for name, path in (("language model", config.LM_MODEL), ("DiT", config.DIT_MODEL),
                       ("audio decoder", config.DECODER_MODEL), ("transcriber", config.TRANSCRIBER_MODEL)):
        p = Path(path)
        logger.info("  %-14s %s%s", name + ":", p, " (missing)" if not p.exists() else "")
    if not (config.BIN_DIR / "am-synth").exists():
        logger.warning("  bin/am-synth not found - copy the built tool into bin/ (see bin/PutBinariesHere.txt)")


log_startup()


# --- helpers ---------------------------------------------------------------

def safe_int(val, default):
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return default


def safe_float(val, default):
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def _clean_str(form, key):
    v = form.get(key)
    return v.strip() if v else ""


def build_request(form):
    """Turn form data into an AceRequest JSON dict, omitting unset/optional fields.

    Only acemusic's real schema fields are emitted (caption, lyrics, plan, score,
    bpm, keyscale, timesignature, duration, abc, seeds, sampler, steps, streaming,
    redo, batch sizes, the three sampling recipes, output_format, mp3_bitrate).
    Unset optional fields are left out so defaults apply server-side.
    """
    req = {"caption": _clean_str(form, "caption")}

    lyrics = _clean_str(form, "lyrics")
    if lyrics:
        req["lyrics"] = lyrics
    plan = _clean_str(form, "plan")
    if plan:
        req["plan"] = plan
    score = _clean_str(form, "score")
    if score:
        req["score"] = score

    bpm = safe_int(form.get("bpm"), -1)
    if bpm != -1:
        req["bpm"] = bpm
    duration = safe_int(form.get("duration"), -1)
    if duration != -1:
        req["duration"] = duration
    keyscale = _clean_str(form, "keyscale")
    if keyscale:
        req["keyscale"] = keyscale
    timesignature = _clean_str(form, "timesignature")
    if timesignature:
        req["timesignature"] = timesignature

    if form.get("abc") == "on":
        req["abc"] = True

    seed = safe_int(form.get("seed"), -1)
    if seed != -1:
        req["seed"] = seed
    lm_seed = safe_int(form.get("lm_seed"), -1)
    if lm_seed != -1:
        req["lm_seed"] = lm_seed

    sampler = _clean_str(form, "sampler") or "ab3"
    if sampler not in ("ab3", "euler"):
        sampler = "ab3"
    if sampler != "ab3":
        req["sampler"] = sampler

    steps = safe_int(form.get("steps"), -1)
    if steps != -1:
        req["steps"] = steps

    # streaming defaults true; only send when the user turned it off.
    if form.get("streaming") == "off":
        req["streaming"] = False

    redo = safe_int(form.get("redo"), 16)
    if redo not in (12, 16, 32):
        redo = 16
    if redo != 16:
        req["redo"] = redo

    out_fmt = (_clean_str(form, "output_format") or "mp3").lower()
    if out_fmt not in config.OUTPUT_FORMATS:
        out_fmt = "mp3"
    if out_fmt != "mp3":
        req["output_format"] = out_fmt

    lm_batch = safe_int(form.get("lm_batch_size"), 1)
    if lm_batch > 1:
        req["lm_batch_size"] = lm_batch
    synth_batch = safe_int(form.get("synth_batch_size"), 1)
    if synth_batch > 1:
        req["synth_batch_size"] = synth_batch

    # Per-stage sampling recipes: only include knobs the user actually set.
    recipe_keys = ["temperature", "top_k", "top_p", "repetition_penalty", "penalty_window"]
    recipe_default = {"temperature": 0.0, "top_k": 0, "top_p": 0.0,
                      "repetition_penalty": 0.0, "penalty_window": 0}
    for stage in ("plan_sampling", "abc_sampling", "music_sampling"):
        filled = {}
        for k in recipe_keys:
            raw = form.get(f"{stage}_{k}")
            if raw == "" or raw is None:
                continue
            val = safe_float(raw, recipe_default[k])
            if val != recipe_default[k]:
                filled[k] = val
        if filled:
            req[stage] = filled

    opts = {
        "low_vram": form.get("low_vram") == "on",
        "no_fa": form.get("no_fa") == "on",
        "clamp_fp16": form.get("clamp_fp16") == "on",
        # CUDA backend knobs (ggml-cuda reads these as env vars, not CLI flags).
        # disable_cuda_graphs targets the intermittent "cublasGemmEx ... failed to
        # launch" crash + hour-long hangs on Jetson Orin (sm_87); cublas_compute_f32
        # forces the non-tensor-op cublasSgemm path as an alternative.
        "disable_cuda_graphs": form.get("disable_cuda_graphs") == "on",
        "cublas_compute_f32": form.get("cublas_compute_f32") == "on",
    }
    # Per-request model overrides (Advanced). Empty string -> fall back to config.
    for cfg_name, form_key in (("lm", "model_lm"), ("dit", "model_dit"),
                               ("decoder", "model_decoder")):
        v = _clean_str(form, form_key)
        if v:
            opts[f"model_{cfg_name}"] = v
    return req, out_fmt, opts


def _model_path(opts, cfg_name):
    override = opts.get(f"model_{cfg_name}")
    return override or {
        "lm": config.LM_MODEL, "dit": config.DIT_MODEL, "decoder": config.DECODER_MODEL
    }[cfg_name]


def run_am_synth(req, base, out_fmt, opts):
    """Run am-synth against the request json; return (audio_files, replay_jsons, stderr)."""
    ext = config.ext_for(out_fmt)
    req_path = config.GENERATION_DIR / f"{base}.json"
    req_path.write_text(json.dumps(req, indent=2), encoding="utf-8")

    cmd = [str(config.BIN_DIR / "am-synth"),
           "--lm", _model_path(opts, "lm"),
           "--dit", _model_path(opts, "dit"),
           "--decoder", _model_path(opts, "decoder"),
           "--request", str(req_path),
           "--out", str(config.GENERATION_DIR / f"{base}.{ext}")]
    if opts.get("low_vram"):
        cmd.append("--low-vram")
    if opts.get("no_fa"):
        cmd.append("--no-fa")
    if opts.get("clamp_fp16"):
        cmd.append("--clamp-fp16")

    # Forward ggml-cuda env knobs to am-synth. These are read at backend init
    # inside the native binary, so they must go in the subprocess environment
    # (not on the CLI). Inherit the Flask process's env and add only what's set.
    env = dict(os.environ)
    if opts.get("disable_cuda_graphs"):
        env["GGML_CUDA_DISABLE_GRAPHS"] = "1"
    if opts.get("cublas_compute_f32"):
        env["GGML_CUDA_CUBLAS_COMPUTE_TYPE"] = "f32"

    proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
    # am-synth writes <base>.<ext> (and <base>NN.<ext> per batch track) plus a
    # replay json at the same <base>.json path it was given as --request (it
    # overwrites the request with the replay), so keep every <base>*.json.
    audio = [p for p in config.GENERATION_DIR.glob(f"{base}.*") if p.suffix == "." + ext]
    replays = sorted(config.GENERATION_DIR.glob(f"{base}*.json"))
    logger.info("am-synth: %s -> %d track(s), rc=%s", req.get("caption"), len(audio), proc.returncode)
    if proc.returncode != 0:
        logger.error("am-synth stderr:\n%s", proc.stderr)
    return audio, replays, proc.returncode, (proc.stdout + proc.stderr)


def run_am_transcribe(audio_path, base, melody_only):
    """Run am-transcribe; return (abc_score, stderr)."""
    out_abc = config.GENERATION_DIR / f"{base}.abc"
    cmd = [str(config.BIN_DIR / "am-transcribe"),
           "--model", config.TRANSCRIBER_MODEL,
           "--audio", str(audio_path),
           "--out", str(out_abc)]
    if melody_only:
        cmd.append("--melody-only")
    logger.info("am-transcribe: %s%s", audio_path, " (melody-only)" if melody_only else "")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    score = out_abc.read_text(encoding="utf-8") if out_abc.exists() else ""
    if proc.returncode != 0:
        logger.error("am-transcribe stderr:\n%s", proc.stderr)
    return score, proc.stdout + proc.stderr


def new_base():
    return f"acemusic_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}"


def cleanup_generation():
    removed = 0
    for p in config.GENERATION_DIR.iterdir():
        if p.is_file() and p.suffix in (".json", ".wav", ".mp3", ".abc", ".vae"):
            p.unlink()
            removed += 1
    if removed:
        logger.info("cleanup: removed %d artifact(s)", removed)
    return removed


# --- routes ----------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html",
                           defaults={},
                           model_paths=dict(lm=config.LM_MODEL, dit=config.DIT_MODEL,
                                            decoder=config.DECODER_MODEL,
                                            transcriber=config.TRANSCRIBER_MODEL),
                           output_formats=config.OUTPUT_FORMATS)


@app.route("/api/generate", methods=["POST"])
def api_generate():
    data = request.get_json(silent=True) or {}
    # Accept either a raw form dict or {"prompt":..., "params":{...}}.
    if "params" in data and isinstance(data["params"], dict):
        form = data["params"]
        prompt = data.get("prompt", "")
    else:
        form = data
        prompt = form.get("caption") or form.get("prompt") or ""

    req, out_fmt, opts = build_request(form)
    if not req.get("caption"):
        return jsonify({"status": "error", "message": "caption is required"}), 400

    # Start each run clean: clear artifacts from previous generations so old
    # audio/scores/requests don't accumulate in generation/.
    cleanup_generation()

    logger.info("generate: %s [sampler=%s steps=%s fmt=%s lm=%s dit=%s dec=%s]",
                req["caption"], req.get("sampler", "ab3"), req.get("steps", -1),
                out_fmt, _model_path(opts, "lm").split("/")[-1],
                _model_path(opts, "dit").split("/")[-1], _model_path(opts, "decoder").split("/")[-1])

    base = new_base()
    try:
        audio, replays, rc, logs = run_am_synth(req, base, out_fmt, opts)
    except FileNotFoundError:
        return jsonify({"status": "error",
                        "message": f"am-synth not found in {config.BIN_DIR}. Build it and copy it into bin/."}), 500
    except subprocess.CalledProcessError as e:
        return jsonify({"status": "error", "message": "Synthesis failed",
                        "details": f"Exit code: {e.returncode}\nSTDOUT:\n{e.stdout}\nSTDERR:\n{e.stderr}"}), 500

    if not audio:
        return jsonify({"status": "error", "message": "No audio generated.",
                        "details": logs}), 500

    logger.info("generate done: %d track(s) -> %s", len(audio), base)
    return jsonify({
        "status": "success",
        "prompt": prompt,
        "json_payload": req,
        "wav_url": [f"/download/file?path={p.name}" for p in audio],
        "download_url": f"/download/all?base={base}",
        "base_filename": base,
    })


@app.route("/transcribe", methods=["POST"])
def transcribe():
    """Cover step 1: upload audio -> ABC score. Returns the score to drop into the score field."""
    if request.is_json:
        body = request.get_json(silent=True) or {}
        melody_only = body.get("melody_only") is True
        entry = body.get("audio")
        if not (entry and entry.get("b64")):
            return jsonify({"status": "error", "message": "No audio provided."}), 400
        import base64
        raw = base64.b64decode(entry["b64"])
        fname = secure_filename(entry.get("filename", "source.wav"))
        base = new_base()
        audio_path = config.GENERATION_DIR / f"src_{base}_{fname}"
        audio_path.write_bytes(raw)
    else:
        melody_only = request.form.get("melody_only") == "on"
        file = request.files.get("audio")
        if not file or not file.filename:
            return jsonify({"status": "error", "message": "No audio provided."}), 400
        fname = secure_filename(file.filename)
        base = new_base()
        audio_path = config.GENERATION_DIR / f"src_{base}_{fname}"
        file.save(audio_path)

    try:
        score, logs = run_am_transcribe(audio_path, base, melody_only)
    except FileNotFoundError:
        return jsonify({"status": "error",
                        "message": f"am-transcribe not found in {config.BIN_DIR}. Build it and copy it into bin/."}), 500
    except Exception as e:  # noqa: BLE001
        return jsonify({"status": "error", "message": "Transcription failed", "details": logs}), 500

    return jsonify({"status": "success", "score": score, "base_filename": base, "details": logs})


@app.route("/download/file")
def download_file():
    name = request.args.get("path", "")
    if not secure_filename(name) == name or "/" in name:
        return jsonify({"status": "error", "message": "invalid path"}), 400
    target = config.GENERATION_DIR / name
    if not target.is_file():
        return jsonify({"status": "error", "message": "file not found"}), 404
    return send_file(target, as_attachment=True)


@app.route("/download/all")
def download_all():
    base = request.args.get("base", "")
    if not secure_filename(base) == base:
        return jsonify({"status": "error", "message": "invalid base"}), 400
    files = sorted(p for p in config.GENERATION_DIR.glob(f"{base}*") if p.is_file())
    if not files:
        return jsonify({"status": "error", "message": "no files"}), 404
    # stream a zip without building an in-memory archive
    import io, zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in files:
            zf.write(p, p.name)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"{base}.zip",
                     mimetype="application/zip")


@app.route("/cleanup", methods=["POST"])
def cleanup():
    return jsonify({"status": "success", "removed": cleanup_generation()})


@app.route("/props")
def props():
    """Active model paths + defaults, for clients/UI self-description."""
    return jsonify({
        "lm": config.LM_MODEL, "dit": config.DIT_MODEL, "decoder": config.DECODER_MODEL,
        "transcriber": config.TRANSCRIBER_MODEL,
        "output_formats": config.OUTPUT_FORMATS,
    })


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=3006, debug=False)
