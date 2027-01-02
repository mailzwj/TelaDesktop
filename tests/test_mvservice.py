from __future__ import annotations

import time
from pathlib import Path

from app import mvmedia, mvservice
from app.mv import MvStore


def _inputs(tmp_path: Path) -> dict:
    song = tmp_path / "song.mp3"
    song.write_bytes(b"fake")
    image = tmp_path / "singer.png"
    image.write_bytes(b"fake")
    return {
        "audioPath": str(song),
        "imagePath": str(image),
        "songName": "测试歌名",
        "singerName": "网络歌手",
        "style": "国风",
        "lyrics": "1\n00:00:01,000 --> 00:00:02,000\n歌词",
        "durationS": 10.0,
    }


def _storyboard() -> dict:
    prompt = (
        "subject_definitions:\n<Subject 1> is <Picture 1>.\n"
        "summary:\n[audio reuse] A performance.\n"
        "retention_analysis:\n<Audio 1>: fully_copy.\n"
        "detailed_description:\n[Shot 1] The singer performs.\n"
        "overall_soundscape:\nFrom <Audio 1>.\n"
        "non_diegetic_music:\nFrom <Audio 1>."
    )
    return {
        "shot_1": {
            "start_time": "00:00.000",
            "end_time": "00:05.000",
            "duration": 5.0,
            "prompt": prompt,
        },
        "shot_2": {
            "start_time": "00:05.000",
            "end_time": "00:10.000",
            "duration": 5.0,
            "prompt": prompt,
        },
    }


class FakeJobs:
    def __init__(self) -> None:
        self.status: dict[str, str] = {}
        self.errors: dict[str, dict] = {}
        self.artifacts: dict[str, list[dict]] = {}

    def get(self, job_id: str) -> dict:
        return {
            "id": job_id,
            "status": self.status.get(job_id, "running"),
            "error": self.errors.get(job_id),
            "artifacts": self.artifacts.get(job_id, []),
            "outputPath": "",
        }


class FakeRunner:
    def __init__(self, jobs: FakeJobs, raw_dir: Path) -> None:
        self.jobs = jobs
        self.raw_dir = raw_dir
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.specs: list[dict] = []
        self.titles: list[str] = []
        self.cancelled: list[str] = []
        self.fail_next = ""

    def submit(self, spec, *, title="", extra_args=None, failure_policy="continue"):
        job_id = f"job-{len(self.specs) + 1}"
        self.specs.append(spec)
        self.titles.append(title)
        output = spec.get("output") or {}
        raw_dir = Path(str(output.get("dir") or self.raw_dir))
        name = str(output.get("name") or job_id)
        raw = raw_dir / f"{name}.mp4"
        raw.parent.mkdir(parents=True, exist_ok=True)
        raw.write_bytes(b"raw")
        self.jobs.artifacts[job_id] = [
            {"path": str(raw), "kind": "video", "sizeBytes": 3}
        ]
        if self.fail_next:
            self.jobs.status[job_id] = self.fail_next
            self.jobs.errors[job_id] = {"code": "ENGINE_FAILED", "message": "模拟失败"}
            self.fail_next = ""
        else:
            self.jobs.status[job_id] = "succeeded"
        return {
            "id": job_id,
            "status": "queued",
            "artifacts": [{"path": str(raw), "kind": "video", "sizeBytes": 3}],
        }

    def cancel(self, job_id: str) -> None:
        self.cancelled.append(job_id)
        self.jobs.status[job_id] = "cancelled"


def _service(tmp_path: Path):
    store = MvStore(tmp_path / "mv")
    project = store.create(inputs=_inputs(tmp_path), storyboard=_storyboard())
    jobs = FakeJobs()
    runner = FakeRunner(jobs, tmp_path / "raw")
    service = mvservice.MvService(
        store=store,
        runner=runner,
        jobs=jobs,
        ffmpeg_provider=lambda: "ffmpeg.exe",
        ffprobe_provider=lambda: "ffprobe.exe",
        catalog_provider=lambda: {},
    )
    return store, project, runner, jobs, service


def _fake_media(monkeypatch, tmp_path: Path) -> None:
    def slice_audio(_ffmpeg, _source, _start, _end, output, **_kwargs):
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"RIFF" + b"\0" * 128)
        return output

    def trim_shot(_ffmpeg, _raw, _audio, output, *, keep_frames):
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"mp4")
        return output

    def concat_shots(_ffmpeg, paths, output, **_kwargs):
        assert len(paths) == 2
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"concat")
        return output

    def mux_full_audio(_ffmpeg, _video, _song, output):
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"final")
        return output

    monkeypatch.setattr(mvmedia, "slice_audio", slice_audio)
    monkeypatch.setattr(mvmedia, "trim_shot", trim_shot)
    monkeypatch.setattr(mvmedia, "concat_shots", concat_shots)
    monkeypatch.setattr(mvmedia, "mux_full_audio", mux_full_audio)
    monkeypatch.setattr(mvmedia, "probe_duration", lambda _ffprobe, _path: 10.0)
    monkeypatch.setattr(mvservice, "POLL_INTERVAL_S", 0.01)


def _wait(store: MvStore, project_id: str, statuses: set[str], timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        project = store.load(project_id)
        if project["status"] in statuses:
            return project
        time.sleep(0.01)
    raise AssertionError(f"project did not reach {statuses}: {store.load(project_id)['status']}")


def test_run_two_shots_and_merge(tmp_path: Path, monkeypatch) -> None:
    _fake_media(monkeypatch, tmp_path)
    store, project, runner, _jobs, service = _service(tmp_path)
    service.start(project["id"])
    done = _wait(store, project["id"], {"done", "failed"})
    assert done["status"] == "done", done["final"].get("error")
    assert [shot["status"] for shot in done["shots"]] == ["succeeded", "succeeded"]
    assert len(runner.specs) == 2
    assert runner.specs[0]["audio"]["mode"] == "forced"
    assert [ref["kind"] for ref in runner.specs[0]["refs"]] == ["image", "audio"]
    assert done["final"]["status"] == "done"
    assert done["final"]["path"].endswith("mv.mp4")
    assert Path(done["final"]["path"]).is_file()
    output_root = tmp_path / "output" / "mv" / project["id"]
    assert done["final"]["path"] == str(output_root / "mv.mp4")
    assert done["final"]["concatPath"] == str(
        tmp_path / "mv" / project["id"] / "final" / "concat.mp4"
    )
    for index, shot in enumerate(done["shots"], start=1):
        assert shot["videoPath"] == str(output_root / "shots" / f"shot_{index:03d}.mp4")
        assert Path(shot["videoPath"]).is_file()
        # The engine take stays in the data root; only the trimmed clip is output.
        assert shot["rawPath"] == str(
            tmp_path / "mv" / project["id"] / "raw" / f"{index:03d}" / f"shot_{index:03d}.mp4"
        )


def test_failure_stops_the_loop(tmp_path: Path, monkeypatch) -> None:
    _fake_media(monkeypatch, tmp_path)
    store, project, runner, _jobs, service = _service(tmp_path)
    runner.fail_next = "failed"
    service.start(project["id"])
    failed = _wait(store, project["id"], {"failed", "done"})
    assert failed["status"] == "failed"
    assert failed["shots"][0]["status"] == "failed"
    assert "模拟失败" in failed["shots"][0]["error"]
    assert len(runner.specs) == 1


def test_stop_cancels_current_job_and_marks_stopped(tmp_path: Path, monkeypatch) -> None:
    _fake_media(monkeypatch, tmp_path)
    store, project, runner, jobs, service = _service(tmp_path)
    # Keep the job running until stop is called.
    original_submit = runner.submit

    def slow_submit(spec, **kwargs):
        result = original_submit(spec, **kwargs)
        jobs.status[result["id"]] = "running"
        return result

    runner.submit = slow_submit  # type: ignore[method-assign]
    service.start(project["id"])
    deadline = time.time() + 3
    while not runner.specs and time.time() < deadline:
        time.sleep(0.01)
    assert runner.specs
    service.stop(project["id"])
    stopped = _wait(store, project["id"], {"stopped", "failed", "done"})
    assert stopped["status"] == "stopped"
    assert runner.cancelled
    assert stopped["shots"][0]["status"] == "cancelled"


def test_reconcile_marks_stale_state(tmp_path: Path) -> None:
    store, project, _runner, _jobs, service = _service(tmp_path)
    project["status"] = "rendering"
    project["shots"][0]["status"] = "rendering"
    project["shots"][1]["status"] = "queued"
    store.save(project)
    assert service.reconcile() == 1
    reconciled = store.load(project["id"])
    assert reconciled["status"] == "stopped"
    assert reconciled["shots"][0]["status"] == "interrupted"
    assert reconciled["shots"][1]["status"] == "interrupted"


def test_merge_requires_all_shots(tmp_path: Path, monkeypatch) -> None:
    _fake_media(monkeypatch, tmp_path)
    store, project, _runner, _jobs, service = _service(tmp_path)
    try:
        service.merge(project["id"])
    except Exception as exc:  # noqa: BLE001
        assert getattr(exc, "code", "") == "MV_SHOTS_INCOMPLETE"
    else:
        raise AssertionError("expected MV_SHOTS_INCOMPLETE")


def test_regenerate_one_shot_preserves_the_other(tmp_path: Path, monkeypatch) -> None:
    _fake_media(monkeypatch, tmp_path)
    store, project, runner, _jobs, service = _service(tmp_path)
    service.start(project["id"])
    done = _wait(store, project["id"], {"done", "failed"})
    assert done["status"] == "done"
    assert len(runner.specs) == 2

    new_prompt = (
        "subject_definitions:\n<Audio 1> is the complete song.\n"
        "summary:\nA regenerated shot.\n"
        "retention_analysis:\n<Audio 1>: fully_copy.\n"
        "detailed_description:\n[Shot 1] A new visual.\n"
        "overall_soundscape:\nFrom <Audio 1>.\n"
        "non_diegetic_music:\nFrom <Audio 1>."
    )
    started = service.regenerate_shot(project["id"], 2, new_prompt)
    assert started["status"] == "rendering"
    regenerated = _wait(store, project["id"], {"done", "failed"})
    assert regenerated["status"] == "done"
    assert regenerated["shots"][1]["prompt"] == new_prompt
    assert len(runner.specs) == 3
    assert runner.specs[2]["prompt"]["text"] == new_prompt
    assert regenerated["shots"][0]["videoPath"] == done["shots"][0]["videoPath"]
