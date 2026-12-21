# SpeechRenderer · v0.2.0-alpha16

alpha16 turns the previously-reserved `speech` renderer into a real output path over any Practice `LanguageView`.

```text
PracticeItem
  -> LanguageView(language=...)
  -> OutputBinding(renderer="speech")
  -> SpeechRenderer
       |- server TTS provider (preferred when configured)
       `- browser speechSynthesis (zero-config Web UI fallback)
```

## Language independence

There is no global speech target language. Each output channel selects its own LanguageView. Examples that are ordinary configurations rather than special modes:

- English source -> Japanese speech prompt -> Chinese text calibration.
- Japanese source -> Chinese speech prompt -> Japanese source text peek.
- Source-language TTS for standardized/slower re-reading.

## Server provider

The first server adapter is OpenAI-compatible `POST /audio/speech`.

Environment:

```text
JP_DTT_SPEECH_PROVIDER=auto
JP_DTT_SPEECH_REMOTE_BASE_URL=http://127.0.0.1:8000/v1
JP_DTT_SPEECH_REMOTE_API_KEY=
JP_DTT_SPEECH_REMOTE_MODEL=<tts-model>
JP_DTT_SPEECH_DEFAULT_VOICE=alloy
JP_DTT_SPEECH_TIMEOUT_SECONDS=60
JP_DTT_SPEECH_CACHE_DIR=<optional path>
```

The provider boundary is independent from Practice. A future Qwen TTS/local provider can implement the same speech service contract without changing recipes.

## Persistent synthesis cache

Server results are cached by provider/model/text/language/voice/speed/format. Replaying the same LanguageView does not require another synthesis request unless a relevant render parameter changes.

## Web fallback

If no server provider is configured or server synthesis fails, the Web UI uses browser `speechSynthesis` when available. Browser voice availability and quality are platform/browser dependent.

## APIs

- `GET /api/v1/speech/capabilities`
- `POST /api/v1/speech/synthesize`
- `GET /api/v1/practice/render-contract`

## Boundary

alpha16 implements complete-text speech rendering for Practice. It does **not** implement realtime interpretation scheduling. The following remain next-stage work:

- semantic/phrase commit before irreversible speech output;
- streaming TTS queue;
- interruption/revision policy;
- original/translated audio ducking/mixing;
- live speech latency presets;
- speaker/voice routing.

## alpha17 update

alpha17 keeps SpeechRenderer unchanged as the text-to-audio renderer and adds a separate realtime
`SpeechCommitScheduler` above it. Practice speech remains complete-text rendering. Realtime media
speech now commits finalized TranslationVariant objects through `media.speech.commit`, with bounded
backlog and client-side original-audio routing. Phrase-level/partial commit remains intentionally
unimplemented.
