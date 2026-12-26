Drop the acemusic.cpp GGUF models here. Default names (overridable via env vars
or the Advanced > Model paths fields in the UI):

    ACE-Music-V1-Flash-lm-Q8_0.gguf          language model      -> ACEMUSIC_LM
    ACE-Music-V1-Flash-dit-Q8_0.gguf         DiT                 -> ACEMUSIC_DIT
    ACE-Music-V1-Flash-decoder-F32.gguf      audio decoder       -> ACEMUSIC_DECODER
    SheetSage2-Q8_0.gguf                     transcriber (covers) -> ACEMUSIC_TRANSCRIBER
        (MERT must sit beside the transcriber for /transcribe to work)

The decoder ships F32 only (its weights are the audio). Q8_0 is near-lossless
for the others. See acemusic.cpp/README.md "Download models" for the full set
and the optional VAE encoder.

Paths may be absolute, or relative to this models/ folder.
