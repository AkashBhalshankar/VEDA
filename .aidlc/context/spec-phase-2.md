# Spec: VEDA Phase 2 - Voice

## Goal
Talk to VEDA: hold a push-to-talk hotkey, speak English, Telugu or Hindi, and hear a short spoken reply in the
same language, with typed fallback when audio is unclear. Uses the Phase 1 assistant (router, tools, safety)
unchanged. Plan source: `VEDA.md` sections 6.1, 8, 12 (Phase 2).

## Personas
- P1 - Owner: speaks commands on a CPU-only laptop with the built-in mic, sometimes in noisy places; types when voice fails.

## Stack
- faster-whisper (CTranslate2, int8) with its bundled Silero VAD (ONNX, no PyTorch); NLLB-200-600M (CTranslate2) for
  Telugu/Hindi <-> English; Piper TTS (ONNX) voices en_US-lessac, hi_IN-pratham, te_IN-maya; sounddevice; keyboard.
- Models live under `voice.models_dir` (default `models/`, gitignored, on D:).
- Measured on this laptop (12 threads): base STT ~1.8 s, Telugu-small STT ~3 s, NLLB ~0.4 s, Piper ~0.2 s;
  large-v3-turbo ~25 s (too slow, not used).

## Constraints
- Plan deviations (VEDA.md 14.10): numpy spectral-gating denoiser instead of DeepFilterNet (needs PyTorch, ~1 GB);
  Piper Telugu voice instead of MMS/edge-tts (offline, same quality class); push-to-talk instead of a wake word for now.
- Heavy models load lazily and unload after `voice.idle_unload_sec`.
- Speech end -> first spoken word under 6 s for simple English and Telugu commands.
- Tests use fakes; nothing needs a mic, speakers or model files.

## Feature: F1 - Audio in/out and denoise
- Personas: P1
- Acceptance: recorder captures 16 kHz mono while the push-to-talk key is held (max `voice.max_record_sec`).
- Acceptance: denoiser reduces stationary noise (SNR improves on a noisy test tone) and keeps length.
- Acceptance: VAD keeps only speech; silence yields "no speech".
- Acceptance: player plays audio and can be stopped (interrupt).

## Feature: F2 - Speech to text with language routing
- Personas: P1
- Acceptance: the base model detects the language among `voice.languages` (en, te, hi); English is transcribed by base,
  Telugu by the Telugu-tuned model, Hindi by the Hindi model.
- Acceptance: low confidence (avg logprob / no-speech probability thresholds) is flagged.

## Feature: F3 - Translation and speech output
- Personas: P1
- Acceptance: Telugu/Hindi text is translated to English for the assistant and the reply back to the user's language.
- Acceptance: replies are spoken with the Piper voice for that language; long replies speak the first line and
  say details are on screen.

## Feature: F4 - Voice pipeline and CLI
- Personas: P1
- Acceptance: `python -m veda voice` loop: hold Ctrl+Space, speak, see what was heard and the reply, hear it spoken;
  pressing the key again or saying "stop" interrupts speech.
- Acceptance: unclear audio -> "Didn't catch that, say again or type it." and a typed prompt (typed fallback).
- Acceptance: `python -m veda voice --file clip.wav` runs one turn from a file (no mic).
- Acceptance: approvals work by voice ("yes, do it", "undo that") through the same safety layer.
- Acceptance: `doctor` reports whether voice models are present.

## Out of scope
- Wake word, speaker verification (voice-ID), HUD listening indicator (Phase 3), dictation into other apps.
