from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

worker_path = Path(__file__).resolve().parents[1] / "worker.py"
spec = importlib.util.spec_from_file_location("jp_dtt_worker_self_test", worker_path)
assert spec and spec.loader
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)


class Segment:
    text = " テストです。"
    avg_logprob = -0.1
    no_speech_prob = 0.01
    compression_ratio = 1.0


class Info:
    language = "ja"
    language_probability = 0.99
    all_language_probs = [("ja", 0.99), ("en", 0.01)]


class FakeModel:
    def transcribe(self, audio, **kwargs):
        assert kwargs["initial_prompt"] == "PROMPT"
        assert kwargs["hotwords"] == "HOTWORDS"
        return iter([Segment()]), Info()


asr = module.AsrBackend()
asr.model = FakeModel()
result = asr.transcribe(
    b"\x00\x00" * 1600,
    {
        "partial": False,
        "second_pass": False,
        "initial_prompt": "PROMPT",
        "hotwords": "HOTWORDS",
    },
)
assert result and result["text"] == "テストです。"

request_id = "test123"
raw = (
    "noise [[JP_DTT_BEGIN:test123]]\n"
    "这是测试译文。\n"
    "[[JP_DTT_END:test123]] tail"
)
assert module.TranslatorBackend._extract_translation(raw, request_id) == "这是测试译文。"

raw_end_label = (
    "[[JP_DTT_BEGIN:test123]]\n"
    "这是测试译文。 END=\n"
    "[[JP_DTT_END:test123]]"
)
assert module.TranslatorBackend._extract_translation(raw_end_label, request_id) == "这是测试译文。"
prompt = module.TranslatorBackend.prompt({"text":"テスト"}, request_id)
assert f"BEGIN=[[JP_DTT_BEGIN:{request_id}]]" not in prompt
assert f"END=[[JP_DTT_END:{request_id}]]" not in prompt


raw_cli_noise_and_mutated_end = (
    " /regen regenerate the last response\n"
    " /clear clear the chat history\n"
    "Chat history cleared.\n\n> "
    "[[JP_DTT_BEGIN:test123]]这是从真实 llama-cli 噪声中提取的译文。"
    "[[JP_DTT_END:test12]]\n> "
)
assert module.TranslatorBackend._extract_translation(
    raw_cli_noise_and_mutated_end, request_id
) == "这是从真实 llama-cli 噪声中提取的译文。"
assert "[[JP_DTT_END]]" in prompt

bad_outputs = [
    "Error: request (889 tokens) exceeds the available context size (4096 tokens), try increasing it >",
    "Error: Failed to initialize samplers: Unexpected empty grammar stack",
]
for value in bad_outputs:
    try:
        module.TranslatorBackend._validate_translation(value, "原文", "ja")
    except RuntimeError:
        continue
    raise AssertionError(f"runtime error was accepted as translation: {value}")



# r5 translation-quality regression: useful Chinese subtitles may retain a
# short Japanese sound word or necessary proper name, while an untranslated
# Japanese sentence must still be rejected.
source_sound = "運転中に突然ドンという音がして、耳にけがをしました。"
translated_sound = "警方表示，现场听到「ドン」という声音。"
assert module.TranslatorBackend._validate_translation(
    translated_sound, source_sound, "ja"
) == translated_sound

source_name = "ウクライナのゼレンスキー大統領と会談しました。"
translated_name = "他与乌克兰总统ゼレンスキー举行了会谈。"
assert module.TranslatorBackend._validate_translation(
    translated_name, source_name, "ja"
) == translated_name

untranslated = "警察によりますと、現場では大きな音が聞こえました。"
try:
    module.TranslatorBackend._validate_translation(untranslated, untranslated, "ja")
except module.TranslationQualityError:
    pass
else:
    raise AssertionError("untranslated Japanese sentence was accepted")

print("JP-DTT v0.1.4 Raw HTTP r5 framing/quality self-test: OK")
