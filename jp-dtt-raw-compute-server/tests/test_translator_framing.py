from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
WORKER_PATH = ROOT / "worker.py"
spec = importlib.util.spec_from_file_location("jp_dtt_worker_framing_tests", WORKER_PATH)
assert spec and spec.loader
worker = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = worker
spec.loader.exec_module(worker)


def test_prompt_uses_request_specific_begin_and_static_end_marker():
    prompt = worker.TranslatorBackend.prompt(
        {"text": "テスト", "source_language": "ja"},
        "abc12345",
    )
    assert "[[JP_DTT_BEGIN:abc12345]]" in prompt
    assert "[[JP_DTT_END]]" in prompt
    assert "[[JP_DTT_END:abc12345]]" not in prompt


def test_extracts_real_llama_cli_output_when_legacy_end_id_loses_a_digit():
    raw = (
        "xit\n /regen regenerate the last response\n"
        " /clear clear the chat history\n"
        " /read <file> add a text file\n"
        " /glob <pattern> add text files using globbing pattern\n\n\n"
        "> \nChat history cleared.\n\n> \n"
        "[[JP_DTT_BEGIN:f8f795585329]]正在努力确保获得赞成票。"
        " [[JP_DTT_END:f8f79558529]]\n\n> "
    )
    assert (
        worker.TranslatorBackend._extract_translation(raw, "f8f795585329")
        == "正在努力确保获得赞成票。"
    )


def test_extracts_real_llama_cli_output_when_legacy_end_id_loses_middle_digits():
    raw = (
        "\n /regen regenerate the last response\n"
        " /clear clear the chat history\n"
        " /read <file> add a text file\n"
        " /glob <pattern> add text files using globbing pattern\n\n\n"
        "> \nChat history cleared.\n\n> \n"
        "[[JP_DTT_BEGIN:fa117d286205]]因涉嫌逃税约3亿6700万日元，"
        " [[JP_DTT_END:fa117d2805]]\n\n> "
    )
    assert (
        worker.TranslatorBackend._extract_translation(raw, "fa117d286205")
        == "因涉嫌逃税约3亿6700万日元，"
    )


def test_static_end_marker_is_extracted_from_noisy_stdout():
    raw = (
        "startup help\n> Chat history cleared.\n> "
        "[[JP_DTT_BEGIN:deadbeef]]这是新的译文。[[JP_DTT_END]]\n> "
    )
    assert worker.TranslatorBackend._extract_translation(raw, "deadbeef") == "这是新的译文。"


def test_exact_begin_marker_preserves_request_isolation():
    raw = (
        "[[JP_DTT_BEGIN:old00000]]旧译文[[JP_DTT_END]]\n"
        "[[JP_DTT_BEGIN:new00000]]新译文[[JP_DTT_END:mutated]]"
    )
    assert worker.TranslatorBackend._extract_translation(raw, "new00000") == "新译文"
    assert worker.TranslatorBackend._extract_translation(raw, "missing0") is None


def test_clear_history_consumes_cli_help_and_ack_before_translation():
    backend = worker.TranslatorBackend()
    writes: list[str] = []

    class FakeStdin:
        def write(self, value) -> None:
            writes.append(value)
            decoded = value.decode("utf-8") if isinstance(value, bytes) else value
            if decoded == "/clear\n":
                noise = (
                    " /regen regenerate the last response\n"
                    " /clear clear the chat history\n"
                    " /read <file> add a text file\n"
                    "Chat history cleared.\n\n> "
                )
                for character in noise:
                    backend.stdout_queue.put(character)

        def flush(self) -> None:
            return None

    class FakeProcess:
        stdin = FakeStdin()

        @staticmethod
        def poll():
            return None

    backend.process = FakeProcess()
    backend._clear_persistent_history()
    assert writes == [b"/clear\n"]
    assert backend.stdout_queue.empty()


def test_translation_quality_allows_short_chinese_with_quoted_japanese_phrase():
    source = "運転中に突然ドンという音がして、耳にけがをしました。"
    translated = "警方表示，现场听到「ドン」という声音。"
    assert worker.TranslatorBackend._validate_translation(
        translated, source, "ja"
    ) == translated


def test_translation_quality_allows_chinese_with_untranslated_proper_name():
    source = "ウクライナのゼレンスキー大統領と会談しました。"
    translated = "他与乌克兰总统ゼレンスキー举行了会谈。"
    assert worker.TranslatorBackend._validate_translation(
        translated, source, "ja"
    ) == translated


def test_translation_quality_rejects_exact_japanese_copy_even_when_short():
    source = "岸田首相は"
    try:
        worker.TranslatorBackend._validate_translation(source, source, "ja")
        raise AssertionError("exact Japanese copy was accepted")
    except worker.TranslationQualityError as exc:
        assert exc.candidate == source
        assert exc.metrics["source_similarity"] == 1.0


def test_translation_quality_rejects_untranslated_japanese_sentence():
    source = "警察によりますと、現場では大きな音が聞こえました。"
    try:
        worker.TranslatorBackend._validate_translation(source, source, "ja")
        raise AssertionError("untranslated Japanese sentence was accepted")
    except worker.TranslationQualityError as exc:
        assert exc.metrics["kana_count"] >= 10


def test_quality_failure_uses_persistent_repair_without_loading_second_model():
    backend = worker.TranslatorBackend()
    backend.backend = "cli_persistent"
    calls: list[str] = []
    stopped: list[bool] = []

    backend.ensure_loaded = lambda: None

    def fake_persistent(prompt, *, request_id, source_text, source_language):
        calls.append(prompt)
        if len(calls) == 1:
            raise worker.TranslationQualityError(
                "mixed output",
                candidate="现场听到ドンという声音。",
                metrics=worker.translation_quality_metrics(
                    "现场听到ドンという声音。", source_text
                ),
            )
        assert "候选译文" in prompt
        return "现场听到砰的一声。"

    backend._persistent_translate = fake_persistent
    backend._stop_persistent_cli = lambda: stopped.append(True)
    backend._cli_translate = lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("single-turn CLI should not be used when persistent repair succeeds")
    )

    result = backend.translate(
        {
            "text": "突然ドンという音がしました。",
            "source_language": "ja",
            "language_mode": "single",
        }
    )
    assert result is not None
    assert result["text"] == "现场听到砰的一声。"
    assert result["backend"] == "host_llama_cli_persistent_quality_repair"
    assert result["fallback_used"] is True
    assert stopped == []
    assert len(calls) == 2


def test_binary_stream_decoder_reassembles_multibyte_utf8():
    import io
    import queue

    backend = worker.TranslatorBackend()
    target: queue.Queue[str] = queue.Queue()
    payload = "[[JP_DTT_BEGIN:x]]中文テスト[[JP_DTT_END]]".encode("utf-8")
    backend._drain_stream(io.BytesIO(payload), target)
    text = ""
    while not target.empty():
        text += target.get_nowait()
    assert "中文テスト" in text
    assert worker.TranslatorBackend._extract_translation(text, "x") == "中文テスト"


def test_persistent_stdin_encodes_utf8_for_binary_pipe():
    backend = worker.TranslatorBackend()
    writes: list[bytes] = []

    class FakeBinaryStdin:
        def write(self, value: bytes) -> None:
            assert isinstance(value, bytes)
            writes.append(value)

        def flush(self) -> None:
            return None

    class FakeProcess:
        stdin = FakeBinaryStdin()

    backend.process = FakeProcess()
    backend._write_persistent_stdin("中文テスト\n")
    assert writes == ["中文テスト\n".encode("utf-8")]



def test_persistent_cli_retries_windows_einval_without_create_no_window(monkeypatch):
    backend = worker.TranslatorBackend()
    calls = []

    class FakeStream:
        def read(self, _size=1):
            return b""

    class FakeStdin:
        def write(self, value):
            return len(value)
        def flush(self):
            return None

    class FakeProcess:
        stdin = FakeStdin()
        stdout = FakeStream()
        stderr = FakeStream()
        returncode = None
        @staticmethod
        def poll():
            return None

    def fake_popen(command, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise OSError(22, "Invalid argument")
        return FakeProcess()

    monkeypatch.setattr(worker, "SETTINGS", worker.replace(
        worker.SETTINGS,
        llama_cli="C:/fake/llama-cli.exe",
        llama_model="C:/fake/model.gguf",
    ))
    monkeypatch.setattr(worker.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(worker.os, "name", "nt")
    monkeypatch.setattr(backend, "_cli_supports", lambda flag: False)
    monkeypatch.setattr(worker.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)

    backend._start_persistent_cli()
    assert len(calls) == 2
    assert calls[0]["text"] is False
    assert calls[0]["bufsize"] == 0
    assert calls[0]["creationflags"] == 0x08000000
    assert calls[1]["creationflags"] == 0
    backend._stop_persistent_cli()


def test_resolve_llama_server_from_cli_sibling(tmp_path, monkeypatch):
    cli = tmp_path / "llama-cli.exe"
    server = tmp_path / "llama-server.exe"
    cli.write_bytes(b"")
    server.write_bytes(b"")
    monkeypatch.setattr(worker, "SETTINGS", worker.replace(
        worker.SETTINGS,
        llama_cli=str(cli),
        llama_server=None,
    ))
    backend = worker.TranslatorBackend()
    assert backend._resolve_llama_server() == str(server)


def test_server_translate_uses_openai_chat_endpoint_and_framing(monkeypatch):
    backend = worker.TranslatorBackend()
    backend.server_url = "http://127.0.0.1:43210"
    backend.server_process = object()
    backend._active_target_language = "zh-Hans"
    backend._start_llama_server = lambda: None
    captured = {}

    class FakeResponse:
        status = 200
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self):
            return worker.json.dumps({
                "choices": [{"message": {"content": "[[JP_DTT_BEGIN:req123]]测试[[JP_DTT_END]]"}}]
            }, ensure_ascii=False).encode("utf-8")

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["body"] = worker.json.loads(request.data.decode("utf-8"))
        captured["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr(worker.urllib.request, "urlopen", fake_urlopen)
    result = backend._server_translate(
        "translate me",
        request_id="req123",
        source_text="テスト",
        source_language="ja",
    )
    assert result == "测试"
    assert captured["url"].endswith("/v1/chat/completions")
    assert captured["body"]["stream"] is False
    assert captured["body"]["temperature"] == 0


def test_auto_backend_prefers_server_over_cli_when_python_unavailable(tmp_path, monkeypatch):
    cli = tmp_path / "llama-cli.exe"
    server = tmp_path / "llama-server.exe"
    model = tmp_path / "model.gguf"
    cli.write_bytes(b"")
    server.write_bytes(b"")
    model.write_bytes(b"")
    monkeypatch.setattr(worker, "SETTINGS", worker.replace(
        worker.SETTINGS,
        translator_backend="server",
        llama_cli=str(cli),
        llama_server=None,
        llama_model=str(model),
    ))
    backend = worker.TranslatorBackend()
    assert backend._select_backend() == "server"


def test_managed_server_bind_and_connect_hosts_are_independent(monkeypatch):
    backend = worker.TranslatorBackend()
    monkeypatch.setattr(worker, "SETTINGS", worker.replace(
        worker.SETTINGS,
        llama_server_bind_host="0.0.0.0",
        llama_server_connect_host="router-hairpin.example",
        llama_server_base_url=None,
    ))
    assert backend._default_server_connect_host() == "router-hairpin.example"
    assert backend._http_host("router-hairpin.example") == "router-hairpin.example"
    assert backend._http_host("::1") == "[::1]"


def test_managed_server_defaults_to_loopback_connect_for_wildcard_bind(monkeypatch):
    backend = worker.TranslatorBackend()
    monkeypatch.setattr(worker, "SETTINGS", worker.replace(
        worker.SETTINGS,
        llama_server_bind_host="0.0.0.0",
        llama_server_connect_host=None,
        llama_server_base_url=None,
    ))
    assert backend._default_server_connect_host() == "127.0.0.1"


def test_external_server_base_url_skips_process_launch(monkeypatch):
    backend = worker.TranslatorBackend()
    monkeypatch.setattr(worker, "SETTINGS", worker.replace(
        worker.SETTINGS,
        llama_server_base_url="http://route.example:9931",
        llama_server_api_key="external-key",
        llama_model=None,
    ))
    called = {"health": 0}
    monkeypatch.setattr(backend, "_wait_for_llama_server_health", lambda: called.__setitem__("health", called["health"] + 1))
    backend._start_llama_server()
    assert backend.server_external is True
    assert backend.server_process is None
    assert backend.server_url == "http://route.example:9931"
    assert backend.server_api_key == "external-key"
    assert called["health"] == 1


def test_server_translate_sends_bearer_api_key(monkeypatch):
    backend = worker.TranslatorBackend()
    backend.server_url = "http://route.example:9931"
    backend.server_external = True
    backend.server_api_key = "secret-key"
    backend._active_target_language = "zh-Hans"
    backend._start_llama_server = lambda: None
    captured = {}

    class FakeResponse:
        status = 200
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self):
            return worker.json.dumps({
                "choices": [{"message": {"content": "[[JP_DTT_BEGIN:reqkey]]测试[[JP_DTT_END]]"}}]
            }, ensure_ascii=False).encode("utf-8")

    def fake_urlopen(request, timeout):
        captured["authorization"] = request.get_header("Authorization")
        return FakeResponse()

    monkeypatch.setattr(worker.urllib.request, "urlopen", fake_urlopen)
    assert backend._server_translate(
        "translate me",
        request_id="reqkey",
        source_text="テスト",
        source_language="ja",
    ) == "测试"
    assert captured["authorization"] == "Bearer secret-key"


def test_legacy_minus_one_gpu_layers_migrates_to_auto(monkeypatch):
    monkeypatch.setattr(worker, "SETTINGS", worker.replace(worker.SETTINGS, llama_gpu_layers="-1"))
    assert worker.TranslatorBackend._normalized_gpu_layers() is None


def test_explicit_gpu_layer_policy_is_preserved(monkeypatch):
    monkeypatch.setattr(worker, "SETTINGS", worker.replace(worker.SETTINGS, llama_gpu_layers="all"))
    assert worker.TranslatorBackend._normalized_gpu_layers() == "all"
    monkeypatch.setattr(worker, "SETTINGS", worker.replace(worker.SETTINGS, llama_gpu_layers="24"))
    assert worker.TranslatorBackend._normalized_gpu_layers() == "24"


def test_external_memory_policy_omits_ngl_for_auto_and_adds_fit(monkeypatch):
    monkeypatch.setattr(worker, "SETTINGS", worker.replace(
        worker.SETTINGS,
        llama_gpu_layers="auto",
        llama_fit_target_mib=2048,
        llama_server_parallel=1,
    ))
    backend = worker.TranslatorBackend()
    command = ["llama-server"]
    backend._append_external_memory_policy(
        command,
        supports=lambda flag: flag in {"--fit", "--fit-target", "--parallel"},
        server=True,
    )
    assert "-ngl" not in command
    assert command[-6:] == ["--fit", "on", "--fit-target", "2048", "--parallel", "1"]


def test_external_memory_policy_keeps_numeric_ngl(monkeypatch):
    monkeypatch.setattr(worker, "SETTINGS", worker.replace(
        worker.SETTINGS, llama_gpu_layers="24", llama_fit_target_mib=0
    ))
    backend = worker.TranslatorBackend()
    command = ["llama-cli"]
    backend._append_external_memory_policy(command, supports=lambda flag: False)
    assert command[-2:] == ["-ngl", "24"]
