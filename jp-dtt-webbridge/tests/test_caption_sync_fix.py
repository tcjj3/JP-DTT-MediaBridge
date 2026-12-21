from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_stabilized_partial_asr_is_enabled_by_default():
    config = (ROOT / "app" / "config.py").read_text(encoding="utf-8")
    session = (ROOT / "app" / "language" / "session.py").read_text(encoding="utf-8")
    assert 'JP_DTT_ASR_PARTIAL_ENABLED' in config
    assert '_stable_partial_prefix' in session
    assert 'stable_partial_captions' in session


def test_translation_never_falls_back_to_previous_cue():
    script = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'latestTranslation?.text' not in script
    assert 'finalCueOrder' in script
    assert 'pumpCaptionPresentation' in script
    assert 'lateTranslationQueue' in script
    assert 'const translated = cue.translated_text || ""' in script


def test_translation_queue_is_not_trimmed_at_two():
    session = (ROOT / "app" / "language" / "session.py").read_text(encoding="utf-8")
    assert 'while session.translation_queue.qsize() >= 2' not in session
    assert 'asyncio.Queue(maxsize=64)' in session


def test_vad_release_is_faster_but_configurable():
    config = (ROOT / "app" / "config.py").read_text(encoding="utf-8")
    session = (ROOT / "app" / "language" / "session.py").read_text(encoding="utf-8")
    assert 'JP_DTT_ASR_VAD_MIN_SILENCE_MS' in config
    assert 'min_silence_ms=self.settings.asr_vad_min_silence_ms' in session


def test_fast_speech_translation_is_presented_as_ordered_queue():
    script = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "TRANSLATION_WAIT_MS = 6500" in script
    assert "buildPresentationGroup" in script
    assert "译文滞后${lagSentences}句" in script
    assert "A translation is rendered only with its exact cue/revision" not in script
