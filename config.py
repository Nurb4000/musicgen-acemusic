"""Configuration for musicgen-acemusic.

acemusic.cpp's CLI (am-synth / am-transcribe) takes explicit GGUF paths rather
than a models directory, so the model locations live here and are
overridable at runtime via environment variables. This keeps app.py free of
hard-coded paths and lets a deployment point at whatever GGUFs its machine has.

Override with env vars (absolute or relative to this file's models/ dir):
    ACEMUSIC_LM        language model        default: models/ACE-Music-V1-Flash-lm-Q8_0.gguf
    ACEMUSIC_DIT       DiT                   default: models/ACE-Music-V1-Flash-dit-Q8_0.gguf
    ACEMUSIC_DECODER   audio decoder         default: models/ACE-Music-V1-Flash-decoder-F32.gguf
    ACEMUSIC_TRANSCRIBER SheetSage2 transcriber (MERT must sit beside it) for covers
                         default: models/SheetSage2-Q8_0.gguf

The UI also exposes per-request overrides for all four, which win over env vars.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
BIN_DIR = BASE_DIR / "bin"                 # am-synth / am-transcribe live here
MODELS_DIR = BASE_DIR / "models"
GENERATION_DIR = BASE_DIR / "generation"   # request json, audio, scores land here


def _model_path(env_var: str, filename: str) -> str:
    """Resolve a model path: explicit env var wins, else models/<filename>."""
    explicit = os.environ.get(env_var)
    if explicit:
        return explicit
    return str(MODELS_DIR / filename)


LM_MODEL = _model_path("ACEMUSIC_LM", "ACE-Music-V1-Flash-lm-Q8_0.gguf")
DIT_MODEL = _model_path("ACEMUSIC_DIT", "ACE-Music-V1-Flash-dit-Q8_0.gguf")
DECODER_MODEL = _model_path("ACEMUSIC_DECODER", "ACE-Music-V1-Flash-decoder-F32.gguf")
TRANSCRIBER_MODEL = _model_path("ACEMUSIC_TRANSCRIBER", "SheetSage2-Q8_0.gguf")

# Output formats acemusic accepts (map -> file extension).
OUTPUT_FORMATS = ["mp3", "wav16", "wav24", "wav32"]


def ext_for(fmt: str) -> str:
    return "wav" if fmt.startswith("wav") else "mp3"
