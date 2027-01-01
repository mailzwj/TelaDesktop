from __future__ import annotations

import time
from pathlib import Path

import pytest

from app import directorservice, mvmedia
from app.director import STYLE_BASE_PROFILES, DirectorError, DirectorStore
from app.directorservice import DirectorService
from app.directorspec import render_frames
from app.llm_common import LlmError

_STYLE_ANIME = STYLE_BASE_PROFILES["BASE_ANIME"]["prompt"]


class FakeJobs:
    def __init__(self) -> None:
        self.status: dict[str, str] = {}
        self.artifacts: dict[str, list[dict]] = {}
        self.errors: dict[str, dict] = {}

    def get(self, job_id: str) -> dict:
        return {
            "id": job_id,
            "status": self.status.get(job_id, "running"),
            "error": self.errors.get(job_id),
            "artifacts": self.artifacts.get(job_id, []),
            "outputPath": "",
        }


class FakeRunner:
    def __init__(self, jobs: FakeJobs, tmp_path: Path) -> None:
        self.jobs = jobs
        self.tmp_path = tmp_path
        self.specs: list[dict] = []
        self.cancelled: list[str] = []

    def submit(self, spec, *, title="", extra_args=None, failure_policy="continue"):
        job_id = f"job-{len(self.specs) + 1}"
        self.specs.append(spec)
        output = spec.get("output") or {}
        mode = str(spec.get("mode") or "")
        name = str(output.get("name") or job_id)
        dir_name = str(output.get("dir") or self.tmp_path)
        suffix = ".png" if mode in {"ideogram", "upscale"} else ".mp4"
        raw = Path(dir_name) / f"{name}{suffix}"
        raw.parent.mkdir(parents=True, exist_ok=True)
        raw.write_bytes(b"raw")
        self.jobs.artifacts[job_id] = [{"path": str(raw), "kind": "image" if suffix == ".png" else "video"}]
        self.jobs.status[job_id] = "succeeded"
        return {"id": job_id, "status": "queued", "artifacts": self.jobs.artifacts[job_id]}

    def cancel(self, job_id: str) -> None:
        self.cancelled.append(job_id)
        self.jobs.status[job_id] = "cancelled"


def _project(store: DirectorStore) -> dict:
    project = store.create(
        title="凶宅",
        entry="idea",
        idea="一句话",
        g0={"aspect": "9:16", "styleBase": "BASE_ANIME"},
    )
    project["assets"]["items"] = [
        {
            "id": "a1",
            "slot": 1,
            "role": "character",
            "name": "顾深",
            "seed": 7,
            "aspect": "4:3",
            "megapixels": 2.0,
            "prompt": "Three panels",
            "definition": "The man in Picture 1.",
            "usage": "",
            "anchor": "",
            "textOnly": False,
            "status": "pending",
            "error": "",
            "image": {"raw": "", "path": "", "width": 0, "height": 0, "scale": 2},
        }
    ]
    store.save(project)
    return project


def _service(tmp_path: Path):
    store = DirectorStore(tmp_path / "director", output_dir_provider=lambda: tmp_path / "output")
    jobs = FakeJobs()
    runner = FakeRunner(jobs, tmp_path)
    service = DirectorService(
        store=store,
        runner=runner,
        jobs=jobs,
        ffmpeg_provider=lambda: "ffmpeg.exe",
        ffprobe_provider=lambda: "ffprobe.exe",
        catalog_provider=lambda: {},
        ideogram_ready=lambda: True,
        upscaler_provider=lambda: ("D:/m/relayvsr_x2.safetensors", "D:/m/relayvsr_vae_x2.safetensors"),
    )
    return store, service, runner, jobs


def _fake_media(monkeypatch) -> None:
    def trim_shot(_ffmpeg, _raw, _audio, output, *, keep_frames):
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"mp4")
        return output

    def concat_shots(_ffmpeg, paths, output, **_kwargs):
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"final")
        return output

    monkeypatch.setattr(mvmedia, "trim_shot", trim_shot)
    monkeypatch.setattr(mvmedia, "concat_shots", concat_shots)
    monkeypatch.setattr(directorservice, "POLL_INTERVAL_S", 0.01)


def _wait(store: DirectorStore, project_id: str, predicate, timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        project = store.load(project_id)
        if predicate(project):
            return project
        time.sleep(0.01)
    raise AssertionError(f"director project did not settle: {store.load(project_id).get('stages')}")


def test_failed_asset_is_not_retried_in_a_loop(tmp_path: Path, monkeypatch) -> None:
    store, service, _runner, _jobs = _service(tmp_path)
    project = _project(store)
    calls: list[str] = []

    def always_fail(project_id: str, _project: dict, asset: dict) -> tuple[str, str]:
        calls.append(str(asset.get("id")))
        asset["status"] = "failed"
        asset["error"] = "模拟失败"
        service._patch_asset(project_id, str(asset.get("id")), asset)
        return "failed", "模拟失败"

    monkeypatch.setattr(service, "_generate_asset", always_fail)
    service.start_assets(project["id"])
    settled = _wait(store, project["id"], lambda p: p["stages"]["assets"] in {"done", "failed"})
    assert settled["stages"]["assets"] == "failed"
    assert calls == ["a1"]


def test_start_assets_resets_a_stale_rendering_item(tmp_path: Path) -> None:
    store, service, _runner, _jobs = _service(tmp_path)
    project = _project(store)
    project["assets"]["items"][0]["status"] = "rendering"
    store.save(project)
    calls: list[str] = []

    def fake_generate(project_id: str, _project: dict, asset: dict) -> tuple[str, str]:
        calls.append(str(asset.get("id")))
        asset["status"] = "rendered"
        service._patch_asset(project_id, str(asset.get("id")), asset)
        return "succeeded", ""

    service._generate_asset = fake_generate  # type: ignore[method-assign]
    service.start_assets(project["id"])
    _wait(store, project["id"], lambda p: p["stages"]["assets"] in {"done", "failed"})
    assert calls == ["a1"]


def test_start_assets_with_asset_id_generates_only_that_asset(tmp_path: Path, monkeypatch) -> None:
    _fake_media(monkeypatch)
    store, service, runner, _jobs = _service(tmp_path)
    project = _project(store)
    project["assets"]["items"].append(
        {
            "id": "a2",
            "slot": 2,
            "role": "prop",
            "name": "Prop",
            "seed": None,
            "aspect": "1:1",
            "megapixels": 1.0,
            "prompt": "A prop",
            "definition": "A prop.",
            "usage": "",
            "anchor": "",
            "textOnly": False,
            "status": "pending",
            "error": "",
            "image": {"raw": "", "path": "", "width": 0, "height": 0, "scale": 2},
        }
    )
    store.save(project)
    service.start_assets(project["id"], "a2")
    settled = _wait(store, project["id"], lambda p: p["stages"]["assets"] in {"done", "failed"})
    assert settled["stages"]["assets"] == "done"
    items = {item["id"]: item for item in settled["assets"]["items"]}
    assert items["a1"]["status"] == "pending"
    assert items["a2"]["status"] == "rendered"
    assert items["a2"]["image"]["path"].endswith("02_prop.png")


def test_start_assets_retries_failed_item_on_new_run(tmp_path: Path, monkeypatch) -> None:
    store, service, _runner, _jobs = _service(tmp_path)
    project = _project(store)
    project["assets"]["items"][0]["status"] = "failed"
    project["stages"]["assets"] = "failed"
    store.save(project)
    calls: list[str] = []

    def fake_generate(project_id: str, _project: dict, asset: dict) -> tuple[str, str]:
        calls.append(str(asset.get("id")))
        asset["status"] = "rendered"
        service._patch_asset(project_id, str(asset.get("id")), asset)
        return "succeeded", ""

    monkeypatch.setattr(service, "_generate_asset", fake_generate)
    service.start_assets(project["id"])
    settled = _wait(store, project["id"], lambda p: p["stages"]["assets"] in {"done", "failed"})
    assert settled["stages"]["assets"] == "done"
    assert calls == ["a1"]
    assert settled["assets"]["items"][0]["status"] == "rendered"


def test_assets_generate_runs_ideogram_then_upscale(tmp_path: Path, monkeypatch) -> None:
    _fake_media(monkeypatch)
    store, service, runner, _jobs = _service(tmp_path)
    project = _project(store)
    service.start_assets(project["id"])
    settled = _wait(store, project["id"], lambda p: p["stages"]["assets"] in {"done", "failed"})
    assert settled["stages"]["assets"] == "done", settled.get("assets")
    modes = [spec["mode"] for spec in runner.specs]
    assert modes == ["ideogram", "upscale"]
    item = settled["assets"]["items"][0]
    assert item["status"] == "rendered"
    assert item["image"]["path"].endswith("01_character.png")
    # Ideogram and the video prompt share the G0 style wording.
    assert runner.specs[0]["prompt"]["text"] == f"{_STYLE_ANIME}. Three panels"
    assert item["image"]["styleBase"] == "BASE_ANIME"


def test_render_shot_uses_generated_audio_and_slot_refs(tmp_path: Path, monkeypatch) -> None:
    _fake_media(monkeypatch)
    store, service, runner, _jobs = _service(tmp_path)
    project = _project(store)
    project["assets"]["items"][0]["status"] = "rendered"
    project["assets"]["items"][0]["image"]["path"] = str(tmp_path / "a.png")
    project["assets"]["items"][0]["image"]["styleBase"] = "BASE_ANIME"
    (tmp_path / "a.png").write_bytes(b"png")
    project["stages"]["g0"] = "confirmed"
    project["stages"]["compile"] = "confirmed"
    project["shots"] = [
        {
            "index": 1,
            "title": "段1",
            "durationS": 8.0,
            "subjectIds": ["a1"],
            "anchorIds": [],
            "cuts": [
                {"n": 1, "at": 0.0, "framing": "medium", "angle": "side-45", "camera": "static", "action": "x.", "dialogue": []}
            ],
            "ambient": "",
            "music": "N/A",
            "seam": "hard-cut",
            "status": "pending",
            "prompt": {
                "text": f"subject_definitions:\n...\n\ndetailed_description:\nThe visual style is {_STYLE_ANIME}. A man stands in a room."
            },
            "attempts": 0,
            "jobId": "",
            "rawPath": "",
            "videoPath": "",
            "keepFrames": 0,
            "generationFrames": 0,
            "error": "",
        }
    ]
    store.save(project)
    service.start_render(project["id"])
    settled = _wait(store, project["id"], lambda p: p["stages"]["render"] in {"done", "failed"})
    assert settled["stages"]["render"] == "done", settled.get("final")
    render_specs = [spec for spec in runner.specs if spec["mode"] == "ref2va-multi"]
    assert len(render_specs) == 1
    assert render_specs[0]["audio"]["mode"] == "generate"
    assert render_specs[0]["refs"][0]["path"].endswith("a.png")
    # The engine writes the raw clip into raw/; trimming must not overwrite it
    # at the same path (ffmpeg cannot read and write the same file).
    assert Path(render_specs[0]["output"]["dir"]).name == "raw"
    assert settled["shots"][0]["videoPath"].endswith("shots\\shot_001.mp4") or settled["shots"][0][
        "videoPath"
    ].endswith("shots/shot_001.mp4")
    assert render_specs[0]["output"]["frames"] == render_frames(8.0) == 192
    # The render thread must hand the engine the two-stage split, not a
    # full-length run at the target resolution.
    assert render_specs[0]["latentUpscale"]["enabled"] is True
    assert render_specs[0]["latentUpscale"]["stage1Steps"] == 5
    assert render_specs[0]["latentUpscale"]["scale"] == 2.0
    assert (render_specs[0]["output"]["width"], render_specs[0]["output"]["height"]) == (544, 928)
    assert settled["shots"][0]["generationFrames"] == render_frames(8.0)
    assert settled["shots"][0]["keepFrames"] == render_frames(8.0)
    assert settled["shots"][0]["status"] == "succeeded"
    assert settled["final"]["status"] == "done"
    final_path = Path(settled["final"]["path"])
    assert final_path.parent == tmp_path / "output" / "director" / project["id"] / "final"
    assert final_path.is_file()


def test_regenerate_one_shot_after_full_render_is_not_blocked_by_the_lock(
    tmp_path: Path, monkeypatch
) -> None:
    """Rerunning a single finished shot must be allowed while others stay done.

    The render lock protects parameter changes after a completed render; it
    must not reject the one-shot rerun endpoint, which is the documented way
    to remake one segment.  Only the target becomes pending; the others keep
    their videos and the film is re-merged afterwards.
    """
    _fake_media(monkeypatch)
    store, service, runner, _jobs = _service(tmp_path)
    project = _project(store)
    project["assets"]["items"][0]["status"] = "rendered"
    project["assets"]["items"][0]["image"]["path"] = str(tmp_path / "a.png")
    project["assets"]["items"][0]["image"]["styleBase"] = "BASE_ANIME"
    (tmp_path / "a.png").write_bytes(b"png")
    project["stages"]["g0"] = "confirmed"
    project["stages"]["compile"] = "confirmed"
    project["shots"] = [
        {
            "index": index,
            "title": f"段{index}",
            "durationS": 8.0,
            "subjectIds": ["a1"],
            "anchorIds": [],
            "cuts": [{"n": 1, "at": 0.0, "framing": "medium", "angle": "side", "camera": "static", "action": "x.", "dialogue": []}],
            "ambient": "",
            "music": "N/A",
            "seam": "hard-cut",
            "status": "pending",
            "prompt": {
                "text": f"subject_definitions:\n...\n\ndetailed_description:\nThe visual style is {_STYLE_ANIME}. A man stands in a room."
            },
            "attempts": 0,
            "jobId": "",
            "rawPath": "",
            "videoPath": "",
            "keepFrames": 0,
            "generationFrames": 0,
            "error": "",
        }
        for index in (1, 2)
    ]
    store.save(project)
    service.start_render(project["id"])
    settled = _wait(store, project["id"], lambda p: p["stages"]["render"] in {"done", "failed"})
    assert settled["stages"]["render"] == "done", settled.get("final")
    assert [shot["status"] for shot in settled["shots"]] == ["succeeded", "succeeded"]

    service.regenerate_shot(project["id"], 2)
    settled = _wait(store, project["id"], lambda p: p["stages"]["render"] in {"done", "failed"})
    assert settled["stages"]["render"] == "done", settled.get("final")
    assert settled["shots"][0]["status"] == "succeeded"
    assert settled["shots"][1]["status"] == "succeeded"
    # Only one new render was submitted by the rerun; the finished one is not
    # remade just because its sibling was regenerated.
    render_specs = [spec for spec in runner.specs if spec["mode"] == "ref2va-multi"]
    assert len(render_specs) == 3
    assert render_specs[-1]["output"]["name"] == "shot_002"
    assert settled["final"]["status"] == "done"
    assert Path(settled["final"]["path"]).is_file()


def test_asset_voice_binding_validates_role_and_file(tmp_path: Path) -> None:
    store, service, _runner, _jobs = _service(tmp_path)
    project = _project(store)
    project["assets"]["items"].append(
        {
            "id": "p1",
            "slot": 2,
            "role": "prop",
            "name": "道具",
            "seed": None,
            "aspect": "1:1",
            "megapixels": 1.0,
            "prompt": "A prop",
            "definition": "A prop.",
            "usage": "",
            "anchor": "",
            "voice": {"path": "", "name": ""},
            "textOnly": False,
            "status": "pending",
            "error": "",
            "image": {"raw": "", "path": "", "width": 0, "height": 0, "scale": 2},
        }
    )
    store.save(project)
    voice = tmp_path / "voice.wav"
    voice.write_bytes(b"RIFF")
    with pytest.raises(DirectorError) as caught:
        service.set_asset_voice(project["id"], "a1", str(tmp_path / "missing.wav"))
    assert caught.value.code == "DIRECTOR_VOICE_MISSING"
    with pytest.raises(DirectorError) as caught:
        service.set_asset_voice(project["id"], "p1", str(voice))
    assert caught.value.code == "DIRECTOR_VOICE_ROLE_INVALID"
    updated = service.set_asset_voice(project["id"], "a1", str(voice))
    item = updated["assets"]["items"][0]
    assert item["voice"] == {"path": str(voice), "name": "voice"}


def test_render_rejects_a_missing_voice_reference(tmp_path: Path) -> None:
    store, service, _runner, _jobs = _service(tmp_path)
    project = _project(store)
    project["assets"]["items"][0]["voice"] = {"path": str(tmp_path / "gone.wav"), "name": "gone"}
    project["stages"].update({"g0": "confirmed", "compile": "confirmed"})
    project["shots"] = [
        {
            "index": 1,
            "title": "段1",
            "durationS": 8.0,
            "subjectIds": ["a1"],
            "cuts": [],
            "prompt": {
                "text": f"subject_definitions:\n...\n\ndetailed_description:\nThe visual style is {_STYLE_ANIME}. A man stands in a room."
            },
        }
    ]
    store.save(project)
    with pytest.raises(DirectorError) as caught:
        service.start_render(project["id"])
    assert caught.value.code == "DIRECTOR_VOICE_MISSING"


def test_compile_all_walks_every_shot_and_stops_on_failure(tmp_path: Path) -> None:
    store, service, _runner, _jobs = _service(tmp_path)

    class FakePrompts:
        class _Settings:
            def section(self, name: str) -> dict:
                return {}

        settings = _Settings()

        def __init__(self) -> None:
            self.calls: list[int] = []

        def generate_director_stage(self, payload: dict, *, render_busy: bool = False) -> dict:
            self.calls.append(int(payload["shotIndex"]))
            if int(payload["shotIndex"]) == 2:
                raise LlmError("LLM_BUSY", "模拟失败")
            return {
                "requestId": "r",
                "stage": "compile",
                "data": {"prompt": {"text": "x", "defects": [], "charCount": 1}},
                "defects": [],
                "warnings": [],
            }

    prompts = FakePrompts()
    service.prompts = prompts
    project = _project(store)
    project["stages"]["g0"] = "confirmed"
    project["shots"] = [
        {"index": 1, "title": "一", "durationS": 5.0, "subjectIds": [], "cuts": [], "prompt": {"text": ""}},
        {"index": 2, "title": "二", "durationS": 5.0, "subjectIds": [], "cuts": [], "prompt": {"text": ""}},
        {"index": 3, "title": "三", "durationS": 5.0, "subjectIds": [], "cuts": [], "prompt": {"text": ""}},
    ]
    store.save(project)
    with pytest.raises(LlmError):
        service.compile_all(project["id"], {})
    assert prompts.calls == [1, 2]
    assert store.load(project["id"])["stages"]["compile"] == "failed"


def test_export_feed_writes_three_files(tmp_path: Path) -> None:
    store, service, _runner, _jobs = _service(tmp_path)
    project = _project(store)
    project["assets"]["items"][0]["status"] = "rendered"
    project["stages"]["compile"] = "confirmed"
    project["shots"] = [
        {
            "index": 1,
            "title": "摊牌",
            "durationS": 8.0,
            "prompt": {
                "text": "subject_definitions:\nA\n\nsummary:\nB\n\nretention_analysis:\nC\n\ndetailed_description:\n[Shot 1] D\n\noverall_soundscape:\nE\n\nnon_diegetic_music:\nN/A"
            },
        }
    ]
    store.save(project)
    result = service.export_feed(project["id"])
    assert [item["name"] for item in result["files"]] == ["段01_8s_摊牌.txt", "图槽表.md", "清单.json"]
    assert (tmp_path / "output" / "director" / project["id"] / "feed" / "清单.json").is_file()


def test_reconcile_relocates_legacy_final_to_output(tmp_path: Path) -> None:
    store, service, _runner, _jobs = _service(tmp_path)
    project = _project(store)
    old_dir = store.media_dir(project["id"], "final")
    old = old_dir / "concat.mp4"
    old.write_bytes(b"legacy final")
    project["final"] = {"status": "done", "path": str(old), "concatPath": str(old)}
    store.save(project)

    assert service.reconcile() == 1

    settled = store.load(project["id"])
    final = Path(settled["final"]["path"])
    assert final == tmp_path / "output" / "director" / project["id"] / "final" / "concat.mp4"
    assert final.is_file()
    assert not old.exists()


def test_confirm_requires_validation_and_sets_stale(tmp_path: Path) -> None:
    store, service, _runner, _jobs = _service(tmp_path)
    project = _project(store)
    project["g0"]["styleBase"] = ""
    store.save(project)
    with pytest.raises(DirectorError) as caught:
        service.confirm_stage(project["id"], "g0")
    assert caught.value.code == "DIRECTOR_G0_INCOMPLETE"
    project = store.load(project["id"])
    project["g0"]["styleBase"] = "BASE_ANIME"
    store.save(project)
    done = service.confirm_stage(project["id"], "g0")
    assert done["stages"]["g0"] == "confirmed"


def test_confirm_assets_rejects_an_image_made_for_another_style(tmp_path: Path) -> None:
    store, service, _runner, _jobs = _service(tmp_path)
    project = _project(store)
    project["assets"]["items"][0]["status"] = "rendered"
    project["assets"]["items"][0]["image"].update(
        {"path": str(tmp_path / "a.png"), "styleBase": "BASE_LIVE"}
    )
    store.save(project)
    with pytest.raises(DirectorError) as caught:
        service.confirm_stage(project["id"], "assets")
    assert caught.value.code == "DIRECTOR_ASSET_STYLE_STALE"


def test_confirm_compile_rejects_a_prompt_without_the_locked_style(tmp_path: Path) -> None:
    store, service, _runner, _jobs = _service(tmp_path)
    project = _project(store)
    project["stages"]["g0"] = "confirmed"
    project["shots"] = [
        {
            "index": 1,
            "durationS": 8.0,
            "prompt": {"text": "detailed_description:\n[Shot 1] A man stands in a room."},
        }
    ]
    store.save(project)
    with pytest.raises(DirectorError) as caught:
        service.confirm_stage(project["id"], "compile")
    assert caught.value.code == "DIRECTOR_PROMPT_STYLE_STALE"


def test_skip_script_check_records_trail(tmp_path: Path) -> None:
    store, service, _runner, _jobs = _service(tmp_path)
    project = store.create(
        title="凶宅",
        entry="script",
        script="顾深：你早就知道了。",
        g0={"aspect": "9:16", "styleBase": "BASE_ANIME"},
    )
    project["stages"]["g0"] = "confirmed"
    store.save(project)
    result = service.skip_script_check(project["id"])
    assert result["scriptCheck"]["status"] == "skipped"
    assert result["scriptCheck"]["at"]
    assert result["stages"]["script"] == "done"


def test_generate_stage_passes_the_stage_name_to_the_prompt_service(tmp_path: Path) -> None:
    class FakePrompts:
        class _Settings:
            def section(self, name: str) -> dict:
                return {"skillDir": "", "refsPerStage": 2, "charBudget": 8000}

        settings = _Settings()

        def __init__(self) -> None:
            self.payloads: list[dict] = []

        def generate_director_stage(self, payload: dict, *, render_busy: bool = False) -> dict:
            self.payloads.append(dict(payload))
            return {"requestId": "dr-x", "stage": payload["stage"], "data": {"episodes": [], "segments": []}, "defects": [], "warnings": []}

    store, service, _runner, _jobs = _service(tmp_path)
    prompts = FakePrompts()
    service.prompts = prompts
    project = store.create(
        title="凶宅",
        entry="script",
        script="顾深：你早就知道了。",
        g0={"aspect": "9:16", "styleBase": "BASE_ANIME"},
    )
    project["stages"]["g0"] = "confirmed"
    project["llm"] = {"thinking": "high"}
    store.save(project)
    result = service.generate_stage(project["id"], "script", {})
    assert prompts.payloads[0]["stage"] == "script"
    assert prompts.payloads[0]["project"]["id"] == project["id"]
    assert prompts.payloads[0]["settings"]["refsPerStage"] == 2
    assert prompts.payloads[0]["thinking"] == "high"
    assert result["stage"] == "script"
    assert result["project"]["scriptCheck"]["status"] == "done"


def test_compile_stage_injects_the_locked_style_into_the_saved_prompt(tmp_path: Path) -> None:
    class FakePrompts:
        class _Settings:
            def section(self, name: str) -> dict:
                return {}

        settings = _Settings()

        def generate_director_stage(self, payload: dict, *, render_busy: bool = False) -> dict:
            return {
                "requestId": "dr-style",
                "stage": "compile",
                "data": {
                    "prompt": {
                        "text": "subject_definitions:\n<Subject 1> is ...\n\n"
                        "detailed_description:\n[Shot 1] He walks down the hall.",
                        "defects": [],
                        "warnings": [],
                    }
                },
                "defects": [],
                "warnings": [],
            }

    store, service, _runner, _jobs = _service(tmp_path)
    service.prompts = FakePrompts()
    project = _project(store)
    project["stages"]["g0"] = "confirmed"
    project["shots"] = [
        {
            "index": 1,
            "title": "段1",
            "durationS": 8.0,
            "subjectIds": ["a1"],
            "cuts": [],
            "prompt": {"text": ""},
        }
    ]
    store.save(project)
    result = service.generate_stage(project["id"], "compile", {"shotIndex": 1})
    prompt = result["project"]["shots"][0]["prompt"]
    assert prompt["styleBase"] == "BASE_ANIME"
    assert f"detailed_description:\nThe visual style is {_STYLE_ANIME}. [Shot 1]" in prompt["text"]
    assert prompt["charCount"] == len(prompt["text"])


def test_cancelled_llm_stage_restores_previous_status(tmp_path: Path) -> None:
    class CancelPrompts:
        class _Settings:
            def section(self, name: str) -> dict:
                return {"refsPerStage": 2}

        settings = _Settings()

        def generate_director_stage(self, payload: dict, *, render_busy: bool = False) -> dict:
            raise LlmError("LLM_CANCELLED", "已取消生成")

    store, service, _runner, _jobs = _service(tmp_path)
    service.prompts = CancelPrompts()
    project = store.create(
        title="凶宅",
        entry="script",
        script="顾深：你早就知道了。",
        g0={"aspect": "9:16", "styleBase": "BASE_ANIME"},
    )
    project["stages"].update({"g0": "confirmed", "script": "done"})
    store.save(project)
    with pytest.raises(LlmError) as caught:
        service.generate_stage(project["id"], "script", {})
    assert caught.value.code == "LLM_CANCELLED"
    assert store.load(project["id"])["stages"]["script"] == "done"


def test_cancel_llm_only_for_a_running_llm_stage(tmp_path: Path) -> None:
    class CancelPrompts:
        class _Settings:
            def section(self, name: str) -> dict:
                return {}

        settings = _Settings()
        busy = True

        def __init__(self) -> None:
            self.cancelled = 0

        def cancel(self) -> None:
            self.cancelled += 1

    store, service, _runner, _jobs = _service(tmp_path)
    prompts = CancelPrompts()
    service.prompts = prompts
    project = store.create(
        title="凶宅",
        entry="script",
        script="顾深：你早就知道了。",
        g0={"aspect": "9:16", "styleBase": "BASE_ANIME"},
    )
    assert service.cancel_llm(project["id"]) == {"cancelled": False}
    project["stages"].update({"script": "running"})
    store.save(project)
    assert service.cancel_llm(project["id"]) == {"cancelled": True}
    assert prompts.cancelled == 1


def test_open_llm_stage_rejects_when_llm_busy(tmp_path: Path) -> None:
    store, service, _runner, _jobs = _service(tmp_path)
    project = store.create(
        title="凶宅",
        entry="idea",
        idea="x",
        g0={"aspect": "9:16", "styleBase": "BASE_ANIME"},
    )
    service.llm_busy = True
    with pytest.raises(DirectorError) as caught:
        service.generate_stage(project["id"], "outline", {})
    assert caught.value.code == "DIRECTOR_LLM_BUSY"
