"""Speech rendering providers for LanguageView -> audio output."""

from .service import SpeechService, build_speech_service

__all__ = ["SpeechService", "build_speech_service"]
