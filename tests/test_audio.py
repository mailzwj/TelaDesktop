from __future__ import annotations

import json
import struct
import threading
from pathlib import Path
from typing import Any

import pytest

from app import audio, audiorunner, paths
from app.audiorunner import ASR_KIND, AudioRunner
from app.config import SettingsStore
from app.deps import DepInfo
from app.events import EventBus
from app.jobs import JobError, JobStore


def _settings(tmp_path: Path) -> SettingsStore:
    store = SettingsStore(tmp_path / "settings.json")
    store.update({"paths": {"models": str(tmp_path / "models"), "output": str(tmp_path / "out")}})
    return store


def _gguf(path: Path, spec: dict[str, Any] | None = None, *, family: str = "") -> None:
    """Write a header-only GGUF carrying audio.cpp's model-spec metadata."""
    values: dict[str, str] = {}
    if family:
        values["audiocpp.model_spec.family"] = family
    if spec is not None:
        values["audiocpp.model_spec.json"] = json.dumps(spec)
    payload = bytearray(b"GGUF")
    payload += struct.pack("<IQQ", 3, 0, len(values))
    for key, value in values.items():
        raw = key.encode("utf-8")
        payload += struct.pack("<Q", len(raw)) + raw
        payload += struct.pack("<I", 8)
        raw = value.encode("utf-8")
        payload += struct.pack("<Q", len(raw)) + raw
    path.write_bytes(bytes(payload))


def _tts_model(
    root: Path,
    directory: str,
    *,
    family: str,
    name: str = "",
    tasks: tuple[str, ...] = ("tts", "clone"),
    languages: tuple[str, ...] = ("zh", "en"),
    request_options: tuple[str, ...] | None = None,
    required_options: tuple[str, ...] = (),
) -> Path:
    target = root / audio.TTS_MODEL_DIR / directory
    target.mkdir(parents=True, exist_ok=True)
    spec: dict[str, Any] = {
        "family": family,
        "display_name": name or directory,
        "tasks": list(tasks),
        "languages": list(languages),
    }
    if request_options is not None:
        spec["options"] = {
            "request": [
                {"name": option, "required": option in required_options}
                for option in request_options
            ]
        }
    _gguf(target / "model-q8_0.gguf", spec, family=family)
    return target


def _models(tmp_path: Path) -> Path:
    root = tmp_path / "models" / "audio_models"
    for name in (audio.ASR_MODEL_DIR, audio.ALIGNER_MODEL_DIR):
        target = root / name
        target.mkdir(parents=True)
        (target / "model-q8_0.gguf").write_bytes(b"GGUF")
    _tts_model(
        root,
        audio.DEFAULT_CLONE_MODEL_DIR,
        family="index_tts2",
        name="IndexTTS2",
        languages=("zh", "en", "ja", "es", "ar"),
        request_options=("text", "language", "interval_silence_ms", "text_chunk_size", "text_chunk_mode", "seed"),
    )
    return root


def test_models_public_reports_installed_weights(tmp_path: Path) -> None:
    _models(tmp_path)
    public = audio.models_public(tmp_path / "models")
    assert public["asr"]["installed"] is True
    assert public["aligner"]["installed"] is True
    assert public["clone"]["installed"] is True
    assert public["asr"]["files"][0].endswith("model-q8_0.gguf")
    assert public["root"].endswith("audio_models")
    assert Path(public["ttsRoot"]).name == "tts"
    assert Path(public["ttsRoot"]).parent.name == "audio_models"
    assert public["clones"][0]["directory"] == audio.DEFAULT_CLONE_MODEL_DIR
    assert public["clones"][0]["family"] == "index_tts2"
    assert public["clones"][0]["languages"] == ["zh", "en", "ja", "es", "ar"]
    assert "interval_silence_ms" in public["clones"][0]["requestOptions"]


def test_clone_model_reports_required_reference_text(tmp_path: Path) -> None:
    root = tmp_path / "models" / "audio_models"
    _tts_model(
        root,
        "F5TTS-GGUF",
        family="f5_tts",
        name="F5-TTS",
        tasks=("tts", "clone"),
        request_options=("reference_text", "seed"),
        required_options=("reference_text",),
    )
    public = audio.models_public(tmp_path / "models")
    model = public["clones"][0]
    assert model["directory"] == "F5TTS-GGUF"
    assert model["requiresReferenceText"] is True
    assert model["requestOptions"] == ["reference_text", "seed"]
    # A family that does not mark the transcript as mandatory keeps it optional.
    _tts_model(
        root,
        "CosyVoice3-GGUF",
        family="cosyvoice3",
        request_options=("reference_text",),
    )
    clones = {item["directory"]: item for item in audio.models_public(tmp_path / "models")["clones"]}
    assert clones["CosyVoice3-GGUF"]["requiresReferenceText"] is False


def test_clone_models_are_discovered_under_tts_only(tmp_path: Path) -> None:
    _models(tmp_path)
    root = tmp_path / "models" / "audio_models"
    legacy = root / audio.DEFAULT_CLONE_MODEL_DIR
    legacy.mkdir()
    (legacy / "model-q8_0.gguf").write_bytes(b"GGUF")
    _tts_model(
        root,
        "CosyVoice3-GGUF",
        family="cosyvoice3",
        name="CosyVoice3",
        languages=("zh", "en", "ko"),
    )
    public = audio.models_public(tmp_path / "models")
    directories = [item["directory"] for item in public["clones"]]
    assert directories == ["CosyVoice3-GGUF", audio.DEFAULT_CLONE_MODEL_DIR]
    # The old top-level location is no longer picked up as a TTS model.
    assert public["clone"]["directory"] == audio.DEFAULT_CLONE_MODEL_DIR
    assert public["clone"]["family"] == "index_tts2"


def test_clone_model_selection_rejects_unknown_and_traversal(tmp_path: Path) -> None:
    _models(tmp_path)
    _tts_model(tmp_path / "models" / "audio_models", "CosyVoice3-GGUF", family="cosyvoice3")
    models = audio.discover_clone_models(tmp_path / "models")
    selected = audio.resolve_clone_model(tmp_path / "models", "cosyvoice3-gguf")
    assert selected.family == "cosyvoice3"
    assert [item.directory for item in models] == ["CosyVoice3-GGUF", audio.DEFAULT_CLONE_MODEL_DIR]
    with pytest.raises(audio.AudioError) as exc:
        audio.resolve_clone_model(tmp_path / "models", "../outside")
    assert exc.value.code == "AUDIO_MODEL_UNKNOWN"
    with pytest.raises(audio.AudioError) as exc:
        audio.resolve_clone_model(tmp_path / "models", "missing-model")
    assert exc.value.code == "AUDIO_MODEL_UNKNOWN"


def test_missing_model_is_an_actionable_error(tmp_path: Path) -> None:
    models = audio.resolve_models(tmp_path / "models")
    with pytest.raises(audio.AudioError) as exc:
        audio.require_model(models, "asr")
    assert exc.value.code == "AUDIO_MODEL_MISSING"
    assert "audio_models" in exc.value.detail


def test_model_argument_prefers_q8_when_several_ggufs_exist(tmp_path: Path) -> None:
    root = _models(tmp_path)
    f16 = root / audio.ASR_MODEL_DIR / "model-f16.gguf"
    f16.write_bytes(b"GGUF")
    model = audio.resolve_models(tmp_path / "models")["asr"]
    assert model.argument.name == "model-q8_0.gguf"


def test_clone_text_limit_counts_characters() -> None:
    assert audio.validate_clone_text("字" * 1000)
    with pytest.raises(audio.AudioError) as exc:
        audio.validate_clone_text("字" * 1001)
    assert exc.value.code == "AUDIO_TEXT_TOO_LONG"


def test_reference_text_is_optional_and_bounded() -> None:
    assert audio.validate_reference_text("") == ""
    assert audio.validate_reference_text("  你好  ") == "你好"
    assert audio.validate_reference_text("字" * 1000)
    with pytest.raises(audio.AudioError) as exc:
        audio.validate_reference_text("字" * 1001)
    assert exc.value.code == "AUDIO_REFERENCE_TEXT_TOO_LONG"


def test_source_validation_rejects_unknown_extension(tmp_path: Path) -> None:
    source = tmp_path / "notes.txt"
    source.write_text("x", encoding="utf-8")
    with pytest.raises(audio.AudioError) as exc:
        audio.validate_source(source)
    assert exc.value.code == "AUDIO_SOURCE_UNSUPPORTED"


def test_asr_argv_uses_aligner_and_fixed_chunks_for_srt(tmp_path: Path) -> None:
    argv = audio.build_asr_argv(
        exe=tmp_path / "audiocpp_cli.exe",
        model_dir=tmp_path / "models" / "asr",
        aligner_dir=tmp_path / "models" / "aligner",
        audio_path=tmp_path / "source.wav",
        text_out=tmp_path / "transcript.txt",
        words_out=tmp_path / "words.json",
        language="zh",
        backend="CUDA",
    )
    assert argv[argv.index("--task") + 1] == "asr"
    assert argv[argv.index("--family") + 1] == "qwen3_asr"
    assert argv[argv.index("--backend") + 1] == "cuda"
    assert argv[argv.index("--words-out") + 1] == str(tmp_path / "words.json")
    assert "return_timestamps=true" in argv
    assert "audio_chunk_mode=fixed" in argv
    assert any("qwen3_asr.forced_aligner_path=" in item for item in argv)


def test_asr_argv_without_aligner_has_no_timestamp_options(tmp_path: Path) -> None:
    argv = audio.build_asr_argv(
        exe=tmp_path / "audiocpp_cli.exe",
        model_dir=tmp_path / "models" / "asr",
        aligner_dir=None,
        audio_path=tmp_path / "source.wav",
        text_out=tmp_path / "transcript.txt",
        words_out=None,
        language="auto",
        backend="cpu",
    )
    assert "--words-out" not in argv
    assert "--language" not in argv
    assert not any("return_timestamps" in item for item in argv)


def test_asr_srt_requires_aligner(tmp_path: Path) -> None:
    with pytest.raises(audio.AudioError) as exc:
        audio.build_asr_argv(
            exe=tmp_path / "audiocpp_cli.exe",
            model_dir=tmp_path / "models" / "asr",
            aligner_dir=None,
            audio_path=tmp_path / "source.wav",
            text_out=tmp_path / "transcript.txt",
            words_out=tmp_path / "words.json",
            language="zh",
            backend="cuda",
        )
    assert exc.value.code == "AUDIO_ALIGNER_MISSING"


def test_clone_argv_uses_reference_and_chunking(tmp_path: Path) -> None:
    argv = audio.build_clone_argv(
        exe=tmp_path / "audiocpp_cli.exe",
        model_dir=tmp_path / "models" / "IndexTTS2.5-GGUF",
        reference_path=tmp_path / "ref.wav",
        text="你好",
        out_path=tmp_path / "out.wav",
        language="zh",
        backend="CUDA",
        family="index_tts2",
        seed=7,
        chunk_size=150,
    )
    assert argv[argv.index("--task") + 1] == "clon"
    assert argv[argv.index("--family") + 1] == "index_tts2"
    assert argv[argv.index("--backend") + 1] == "cuda"
    assert argv[argv.index("--voice-ref") + 1] == str(tmp_path / "ref.wav")
    assert argv[argv.index("--text-chunk-size") + 1] == "150"
    assert argv[argv.index("--seed") + 1] == "7"
    assert argv[argv.index("--out-format") + 1] == "pcm16"
    assert "interval_silence_ms=200" in argv
    assert "--reference-text" not in argv


def test_clone_argv_passes_reference_text_when_present(tmp_path: Path) -> None:
    argv = audio.build_clone_argv(
        exe=tmp_path / "audiocpp_cli.exe",
        model_dir=tmp_path / "models" / "CosyVoice3-GGUF",
        reference_path=tmp_path / "ref.wav",
        text="你好",
        out_path=tmp_path / "out.wav",
        language="auto",
        backend="cuda",
        family="cosyvoice3",
        reference_text="这是一段参考内容",
    )
    assert argv[argv.index("--reference-text") + 1] == "这是一段参考内容"
    assert argv[argv.index("--voice-ref") + 1] == str(tmp_path / "ref.wav")


def test_clone_argv_reserves_voxcpm2_encoder_capacity(tmp_path: Path) -> None:
    def build(duration: float | None, family: str = "voxcpm2") -> list[str]:
        return audio.build_clone_argv(
            exe=tmp_path / "audiocpp_cli.exe",
            model_dir=tmp_path / "models" / "VoxCPM2-GGUF",
            reference_path=tmp_path / "ref.wav",
            text="你好",
            out_path=tmp_path / "out.wav",
            language="auto",
            backend="cuda",
            family=family,
            reference_duration_s=duration,
        )

    long_reference = build(17.549)
    assert "--session-option" in long_reference
    assert "voxcpm2.audiovae_encoder_sample_capacity=296960" in long_reference
    # 15 seconds is audio.cpp's default and already covers short references.
    assert "voxcpm2.audiovae_encoder_sample_capacity=240000" in build(5.0)
    # Without a probe result, reserve 32 seconds instead of risking a hard fail.
    assert "voxcpm2.audiovae_encoder_sample_capacity=512000" in build(None)
    # Other families must not receive a VoxCPM2-only session option.
    assert "--session-option" not in build(17.549, family="index_tts2")


def test_diagnose_audio_maps_voxcpm2_capacity_error() -> None:
    error = audiorunner.diagnose_audio(
        1, "audiocpp_cli failed: VoxCPM2 AudioVAE encoder sample capacity exceeded"
    )
    assert error["code"] == "AUDIO_REFERENCE_TOO_LONG"
    assert "5–15" in error["message"] + error["detail"]


def test_clone_argv_omits_family_unsupported_request_options(tmp_path: Path) -> None:
    argv = audio.build_clone_argv(
        exe=tmp_path / "audiocpp_cli.exe",
        model_dir=tmp_path / "models" / "CosyVoice3-GGUF",
        reference_path=tmp_path / "ref.wav",
        text="你好",
        out_path=tmp_path / "out.wav",
        language="zh",
        backend="cuda",
        family="cosyvoice3",
        seed=7,
        request_options=("text_chunk_size", "text_chunk_mode"),
    )
    assert "interval_silence_ms=200" not in argv
    assert "--language" not in argv
    assert "--seed" not in argv
    assert argv[argv.index("--text-chunk-size") + 1] == "150"
    assert argv[argv.index("--family") + 1] == "cosyvoice3"


def test_clone_argv_omits_unknown_family_for_cli_autodetect(tmp_path: Path) -> None:
    argv = audio.build_clone_argv(
        exe=tmp_path / "audiocpp_cli.exe",
        model_dir=tmp_path / "models" / "CustomTTS-GGUF",
        reference_path=tmp_path / "ref.wav",
        text="hello",
        out_path=tmp_path / "out.wav",
        language="auto",
        backend="cpu",
    )
    assert "--family" not in argv
    assert argv[argv.index("--model") + 1] == str(tmp_path / "models" / "CustomTTS-GGUF")


def test_parse_words_accepts_sample_offsets() -> None:
    words = audio.parse_words(
        {
            "sample_rate": 16000,
            "words": [
                {"text": "Hello", "start_sample": 0, "end_sample": 8000},
                {"text": "world", "start_sample": 8000, "end_sample": 16000},
            ],
        }
    )
    assert [(item.text, item.start, item.end) for item in words] == [
        ("Hello", 0.0, 0.5),
        ("world", 0.5, 1.0),
    ]


def test_parse_words_accepts_word_timestamps_and_sequence_steps() -> None:
    words = audio.parse_words(
        {
            "sample_rate": 16000,
            "sequence_steps": [
                {
                    "word_timestamps": [
                        {"word": "one", "start_sample": 0, "end_sample": 8000},
                        {"word": "two", "start_sample": 8000, "end_sample": 16000},
                    ]
                }
            ],
        }
    )
    assert [(item.text, item.start, item.end) for item in words] == [
        ("one", 0.0, 0.5),
        ("two", 0.5, 1.0),
    ]


def test_parse_words_accepts_seconds_and_sorts() -> None:
    words = audio.parse_words(
        {
            "words": [
                {"word": "b", "start": 2.0, "end": 2.5},
                {"word": "a", "start": 1.0, "end": 1.5},
            ]
        }
    )
    assert [item.text for item in words] == ["a", "b"]


def test_build_srt_groups_and_formats_timestamps() -> None:
    words = [
        audio.Word("你好", 0.0, 0.4),
        audio.Word("世界。", 0.4, 0.9),
        audio.Word("下一句", 3.0, 3.6),
    ]
    srt = audio.build_srt(words)
    assert "00:00:00,000 --> 00:00:00,900" in srt
    assert "你好世界。" in srt
    assert "00:00:03,000 --> 00:00:03,600" in srt
    assert srt.strip().split("\n\n")[0].startswith("1\n")


def test_sanitize_asr_text_strips_model_tokens() -> None:
    raw = "language Chinese<asr_text>你好<|im_end|>"
    assert audio.sanitize_asr_text(raw) == "你好"


def test_srt_from_words_file(tmp_path: Path) -> None:
    path = tmp_path / "words.json"
    path.write_text(json.dumps({"words": [{"text": "hi", "start": 0, "end": 0.5}]}), encoding="utf-8")
    srt = audio.srt_from_words_file(path)
    assert "hi" in srt
    assert "00:00:00,000" in srt


class _FakeDependency:
    state = "ok"
    installed = True
    path = "fake-audiocpp.exe"
    detail = ""
    extra = {"backend": "cuda"}

    def resolve(self, *args: Any, **kwargs: Any) -> "_FakeDependency":
        return self


class _FakeProcess:
    def __init__(self, cwd: Path, kind: str) -> None:
        self.pid = 4242
        self._lines = ["loading model", "done"]
        self._cwd = cwd
        self._kind = kind

    def __iter__(self):
        return iter(self._lines)

    @property
    def stdout(self):
        return self

    def wait(self, timeout: float | None = None) -> int:
        return 0


def _runner(tmp_path: Path, monkeypatch, *, kind: str) -> tuple[AudioRunner, JobStore]:
    _models(tmp_path)
    monkeypatch.setattr(paths, "audio_work_dir", lambda: tmp_path / "work")
    def fake_extract(_ffmpeg, _source, destination, **_kwargs):
        Path(destination).write_bytes(b"RIFF")

    monkeypatch.setattr(audiorunner, "extract_audio", fake_extract)

    def fake_popen(argv, **kwargs):
        cwd = Path(kwargs["cwd"])
        if kind == ASR_KIND:
            (cwd / "transcript.txt").write_text("language Chinese<asr_text>你好", encoding="utf-8")
            (cwd / "words.json").write_text(
                json.dumps({"words": [{"text": "你好", "start": 0, "end": 0.5}]}), encoding="utf-8"
            )
        else:
            (cwd / "output.wav").write_bytes(b"RIFF")
        return _FakeProcess(cwd, kind)

    monkeypatch.setattr(audiorunner.subprocess, "Popen", fake_popen)
    store = JobStore(tmp_path / "jobs")
    runner = AudioRunner(
        store=store,
        bus=EventBus(),
        deps=_FakeDependency(),
        settings=_settings(tmp_path),
        ffmpeg_provider=lambda: "ffmpeg.exe",
        ffprobe_provider=lambda: None,
        gpu_lock=threading.Lock(),
    )
    return runner, store


def _wait(store: JobStore, job_id: str) -> dict[str, Any]:
    for _ in range(200):
        job = store.get(job_id)
        if job["status"] not in {"queued", "running"}:
            return job
        import time

        time.sleep(0.02)
    raise AssertionError("audio job did not finish")


def test_runner_asr_text_job_writes_output_tree(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "input.wav"
    source.write_bytes(b"RIFF")
    runner, store = _runner(tmp_path, monkeypatch, kind=ASR_KIND)
    job = runner.submit_asr(str(source), language="zh", output_format="text")
    finished = _wait(store, job["id"])
    assert finished["status"] == "succeeded", finished.get("error")
    out_dir = Path(finished["outputPath"]).parent
    assert out_dir == tmp_path / "out" / "audio" / "asr" / job["id"]
    assert (out_dir / "transcript.txt").read_text(encoding="utf-8").strip() == "你好"
    assert (out_dir / "meta.json").is_file()


def test_runner_asr_srt_job_requires_language(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "input.mp4"
    source.write_bytes(b"fake")
    runner, _store = _runner(tmp_path, monkeypatch, kind=ASR_KIND)
    with pytest.raises(JobError) as exc:
        runner.submit_asr(str(source), language="auto", output_format="srt")
    assert exc.value.code == "AUDIO_SRT_LANGUAGE_REQUIRED"


def test_runner_clone_job_writes_wav(tmp_path: Path, monkeypatch) -> None:
    reference = tmp_path / "ref.wav"
    reference.write_bytes(b"RIFF")
    runner, store = _runner(tmp_path, monkeypatch, kind="audio-clone")
    job = runner.submit_clone(str(reference), "你好", language="zh")
    finished = _wait(store, job["id"])
    assert finished["status"] == "succeeded", finished.get("error")
    out_dir = Path(finished["outputPath"]).parent
    assert out_dir == tmp_path / "out" / "audio" / "clone" / job["id"]
    assert (out_dir / "output.wav").read_bytes() == b"RIFF"
    assert (out_dir / "reference.wav").is_file()


def test_runner_clone_forwards_reference_text(tmp_path: Path, monkeypatch) -> None:
    reference = tmp_path / "ref.wav"
    reference.write_bytes(b"RIFF")
    runner, store = _runner(tmp_path, monkeypatch, kind="audio-clone")
    job = runner.submit_clone(
        str(reference),
        "你好",
        language="zh",
        reference_text="参考音频里说的话",
    )
    finished = _wait(store, job["id"])
    assert finished["status"] == "succeeded", finished.get("error")
    assert finished["spec"]["referenceText"] == "参考音频里说的话"
    argv = finished["argv"]
    assert argv[argv.index("--reference-text") + 1] == "参考音频里说的话"
    out_dir = Path(finished["outputPath"]).parent
    meta = json.loads((out_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["referenceText"] == "参考音频里说的话"


def test_runner_clone_retry_keeps_reference_text(tmp_path: Path, monkeypatch) -> None:
    reference = tmp_path / "ref.wav"
    reference.write_bytes(b"RIFF")
    runner, store = _runner(tmp_path, monkeypatch, kind="audio-clone")
    job = runner.submit_clone(str(reference), "你好", reference_text="参考内容")
    finished = _wait(store, job["id"])
    retried = runner.retry(finished["id"])
    retried_finished = _wait(store, retried["id"])
    assert retried_finished["status"] == "succeeded", retried_finished.get("error")
    assert retried_finished["spec"]["referenceText"] == "参考内容"
    argv = retried_finished["argv"]
    assert argv[argv.index("--reference-text") + 1] == "参考内容"


def test_runner_clone_voxcpm2_reserves_duration_capacity(tmp_path: Path, monkeypatch) -> None:
    reference = tmp_path / "ref.wav"
    reference.write_bytes(b"RIFF")
    _tts_model(
        tmp_path / "models" / "audio_models",
        "VoxCPM2-GGUF",
        family="voxcpm2",
        request_options=("reference_text", "audiovae_encoder_sample_capacity"),
    )
    monkeypatch.setattr(audiorunner, "source_duration", lambda _ffprobe, _source: 17.549)
    runner, store = _runner(tmp_path, monkeypatch, kind="audio-clone")
    job = runner.submit_clone(
        str(reference),
        "你好",
        model="VoxCPM2-GGUF",
        reference_text="参考内容",
    )
    finished = _wait(store, job["id"])
    assert finished["status"] == "succeeded", finished.get("error")
    assert finished["spec"]["referenceDurationS"] == 17.549
    argv = finished["argv"]
    assert "--session-option" in argv
    assert "voxcpm2.audiovae_encoder_sample_capacity=296960" in argv
    meta = json.loads((Path(finished["outputPath"]).parent / "meta.json").read_text(encoding="utf-8"))
    assert meta["referenceDurationS"] == 17.549


def test_runner_clone_uses_selected_tts_model(tmp_path: Path, monkeypatch) -> None:
    reference = tmp_path / "ref.wav"
    reference.write_bytes(b"RIFF")
    _tts_model(
        tmp_path / "models" / "audio_models",
        "CosyVoice3-GGUF",
        family="cosyvoice3",
        name="CosyVoice3",
        languages=("zh", "en", "ko"),
        request_options=("text_chunk_size", "text_chunk_mode", "seed"),
    )
    runner, store = _runner(tmp_path, monkeypatch, kind="audio-clone")
    job = runner.submit_clone(str(reference), "你好", language="ko", model="CosyVoice3-GGUF", seed=7)
    finished = _wait(store, job["id"])
    assert finished["status"] == "succeeded", finished.get("error")
    spec = finished["spec"]
    assert spec["cloneModel"] == "CosyVoice3-GGUF"
    assert spec["family"] == "cosyvoice3"
    assert spec["requestOptions"] == ["text_chunk_size", "text_chunk_mode", "seed"]
    assert spec["language"] == "auto"
    assert spec["model"].endswith("CosyVoice3-GGUF")
    argv = finished["argv"]
    assert argv[argv.index("--family") + 1] == "cosyvoice3"
    assert "--language" not in argv
    assert argv[argv.index("--seed") + 1] == "7"
    assert "interval_silence_ms=200" not in argv


def test_runner_clone_rejects_language_unsupported_by_selected_model(tmp_path: Path, monkeypatch) -> None:
    reference = tmp_path / "ref.wav"
    reference.write_bytes(b"RIFF")
    runner, _store = _runner(tmp_path, monkeypatch, kind="audio-clone")
    with pytest.raises(JobError) as exc:
        runner.submit_clone(str(reference), "你好", language="ko", model=audio.DEFAULT_CLONE_MODEL_DIR)
    assert exc.value.code == "AUDIO_LANGUAGE_UNSUPPORTED"


def test_runner_clone_rejects_unknown_model(tmp_path: Path, monkeypatch) -> None:
    reference = tmp_path / "ref.wav"
    reference.write_bytes(b"RIFF")
    runner, _store = _runner(tmp_path, monkeypatch, kind="audio-clone")
    with pytest.raises(JobError) as exc:
        runner.submit_clone(str(reference), "你好", model="Missing-GGUF")
    assert exc.value.code == "AUDIO_MODEL_UNKNOWN"


def test_runner_clone_rejects_long_text(tmp_path: Path, monkeypatch) -> None:
    reference = tmp_path / "ref.wav"
    reference.write_bytes(b"RIFF")
    runner, _store = _runner(tmp_path, monkeypatch, kind="audio-clone")
    with pytest.raises(JobError) as exc:
        runner.submit_clone(str(reference), "字" * 1001)
    assert exc.value.code == "AUDIO_TEXT_TOO_LONG"
