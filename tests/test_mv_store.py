from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import mv


def _inputs(**overrides):
    data = {
        "audioPath": "C:/media/song.mp3",
        "imagePath": "C:/media/singer.png",
        "songName": "测试歌名",
        "singerName": "网络歌手",
        "style": "国风",
        "lyrics": "1\n00:00:01,000 --> 00:00:02,000\n歌词",
        "durationS": 10.0,
    }
    data.update(overrides)
    return data


def _storyboard(duration_s: float = 10.0):
    return {
        "shot_1": {
            "start_time": "00:00.000",
            "end_time": "00:05.000",
            "duration": 5.0,
            "prompt": "shot one",
        },
        "shot_2": {
            "start_time": "00:05.000",
            "end_time": mv_prompt_time(duration_s),
            "duration": duration_s - 5.0,
            "prompt": "shot two",
        },
    }


def mv_prompt_time(seconds: float) -> str:
    total = int(round(seconds * 1000))
    minutes, remainder = divmod(total, 60_000)
    whole, millis = divmod(remainder, 1000)
    return f"{minutes:02d}:{whole:02d}.{millis:03d}"


def test_shot_frames_follow_the_mv_rule() -> None:
    assert mv.shot_frames(7.54) == (192, 181)
    assert mv.shot_frames(6.0) == (175, 144)
    assert mv.shot_frames(14.0) == (362, 336)
    assert mv.shot_frames(14.99) == (362, 360)
    assert mv.shot_frames(0.2) == (39, 5)


def test_shot_frames_rejects_over_fifteen_seconds() -> None:
    with pytest.raises(mv.MvError):
        mv.shot_frames(15.1)


def test_transition_frames_stay_under_a_quarter_and_inside_the_ceiling() -> None:
    assert mv.transition_frames(5.0, 5.0) == 12
    assert mv.transition_frames(3.0, 3.0) == 12
    assert mv.transition_frames(1.0, 1.0) == 6
    assert mv.transition_frames(14.2, 5.0) == 7
    assert mv.transition_frames(14.4, 5.0) == 0
    assert mv.transition_frames(14.9, 5.0) == 0
    assert mv.transition_frames(0.0, 5.0) == 0


def test_shot_frames_tail_extends_keep_frames() -> None:
    assert mv.shot_frames(5.0, extra_s=0.5) == (158, 132)
    assert mv.shot_frames(5.0) == (158, 120)


def test_create_list_load_update_delete(tmp_path: Path) -> None:
    store = mv.MvStore(tmp_path / "mv")
    project = store.create(inputs=_inputs(), storyboard=_storyboard(), render={"aspect": "9:16"})
    project_id = project["id"]
    assert project["status"] == "confirmed"
    assert project["render"]["aspect"] == "9:16"
    assert project["render"]["selfLift"]["enabled"] is True
    assert project["render"]["selfLift"]["stage1Steps"] == 5
    assert project["render"]["selfLift"]["scale"] == 2.0
    assert [shot["index"] for shot in project["shots"]] == [1, 2]
    assert project["shots"][0]["genFrames"] == 158
    # Shot 1 carries a dissolve tail for the cut into shot 2; shot 2 has none.
    assert project["shots"][0]["nominalFrames"] == 120
    assert project["shots"][0]["transFrames"] == 12
    assert project["shots"][0]["keepFrames"] == 132
    assert project["shots"][1]["transFrames"] == 0
    assert project["shots"][1]["keepFrames"] == project["shots"][1]["nominalFrames"]

    listed = store.list()
    assert len(listed) == 1
    assert listed[0]["id"] == project_id
    assert listed[0]["shotCount"] == 2

    loaded = store.load(project_id)
    assert loaded["inputs"]["songName"] == "测试歌名"

    def mark(project_doc):
        project_doc["shots"][0]["status"] = "succeeded"
        project_doc["shots"][0]["videoPath"] = "shot.mp4"
        project_doc["status"] = "rendering"
        return project_doc

    updated = store.update(project_id, mark)
    assert updated["shots"][0]["status"] == "succeeded"
    assert store.load(project_id)["status"] == "rendering"

    assert store.delete(project_id) is True
    assert store.list() == []
    with pytest.raises(mv.MvError):
        store.load(project_id)


def test_products_are_isolated_under_the_output_dir(tmp_path: Path) -> None:
    output = tmp_path / "renders"
    store = mv.MvStore(tmp_path / "mv", output_dir_provider=lambda: output)
    project = store.create(inputs=_inputs(), storyboard=_storyboard())
    project_id = project["id"]

    assert store.project_dir(project_id) == tmp_path / "mv" / project_id
    assert store.output_dir(project_id) == output / "mv" / project_id

    shot_dir = store.output_media_dir(project_id, "shots")
    assert shot_dir.is_dir()
    assert shot_dir.parent == output / "mv" / project_id
    assert not (tmp_path / "mv" / project_id / "shots").exists()

    # Deleting the project removes both the data record and the output tree.
    assert store.delete(project_id) is True
    assert not store.project_dir(project_id).exists()
    assert not (output / "mv" / project_id).exists()


def test_create_requires_song_image_and_duration(tmp_path: Path) -> None:
    store = mv.MvStore(tmp_path / "mv")
    with pytest.raises(mv.MvError):
        store.create(inputs=_inputs(audioPath=""), storyboard=_storyboard())
    with pytest.raises(mv.MvError):
        store.create(inputs=_inputs(imagePath=""), storyboard=_storyboard())
    with pytest.raises(mv.MvError):
        store.create(inputs=_inputs(durationS=0), storyboard=_storyboard())


def test_storyboard_must_be_contiguous(tmp_path: Path) -> None:
    store = mv.MvStore(tmp_path / "mv")
    board = _storyboard()
    board["shot_2"]["start_time"] = "00:05.200"
    with pytest.raises(mv.MvError):
        store.create(inputs=_inputs(), storyboard=board)


def test_invalid_id_is_rejected(tmp_path: Path) -> None:
    store = mv.MvStore(tmp_path / "mv")
    with pytest.raises(mv.MvError):
        store.load("../escape")
    assert mv.valid_mv_id("mv-20261221-120000-000-001")
    assert not mv.valid_mv_id("Bad ID")


def test_corrupt_project_is_skipped_by_list(tmp_path: Path) -> None:
    root = tmp_path / "mv"
    good = mv.MvStore(root).create(inputs=_inputs(), storyboard=_storyboard())
    broken = root / "mv-broken"
    broken.mkdir(parents=True)
    (broken / "project.json").write_text("{not json", encoding="utf-8")
    listed = mv.MvStore(root).list()
    assert [item["id"] for item in listed] == [good["id"]]


def test_project_size_limit(tmp_path: Path) -> None:
    store = mv.MvStore(tmp_path / "mv")
    project = store.create(inputs=_inputs(), storyboard=_storyboard())
    project["title"] = "x" * (mv.MAX_PROJECT_BYTES + 1)
    with pytest.raises(mv.MvError):
        store.save(project)
