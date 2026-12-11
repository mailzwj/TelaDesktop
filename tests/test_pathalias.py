"""非 ASCII 素材 / 输出路径经 ASCII 别名后仍能落地。

tela 把 `ffprobe` / `ffmpeg` 的路径按 ANSI 代码页传出去，中文路径必然失败
（`ffprobe failed (status 1)` / `ffmpeg: WriteFile failed (win32 error 109)`）。
这里覆盖别名的生成、回迁与清理；ASCII 路径必须是完全无操作。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app import pathalias
from app.command import default_output_path

JOB_ID = "20260101-120000-abcd1234"


# -- helpers ------------------------------------------------------------
def _media(path: Path, payload: bytes = b"media") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def _cn_spec(tmp_path: Path) -> tuple[dict, Path, str]:
    asset = _media(tmp_path / "素材" / "参考.png")
    destination = str(tmp_path / "成片输出" / "成片.mp4")
    spec = {
        "mode": "ref2va-multi",
        "prompt": {"text": "a cat", "negative": ""},
        "refs": [{"id": "r1", "kind": "image", "path": str(asset)}],
        "firstFrame": str(asset),
        "output": {"dir": str(tmp_path / "成片输出"), "name": "成片.mp4", "frames": 73},
    }
    return spec, asset, destination


# -- detection ----------------------------------------------------------
def test_is_ascii() -> None:
    assert pathalias.is_ascii("C:/work/out.mp4")
    assert pathalias.is_ascii("")
    assert not pathalias.is_ascii("C:/工作/out.mp4")
    assert not pathalias.is_ascii("C:/work/成片.mp4")


def test_needed_covers_every_encoder_facing_slot(tmp_path: Path) -> None:
    assert not pathalias.needed({}, None)
    assert not pathalias.needed({"refs": [{"path": "C:/a/b.png"}]}, "C:/out/x.mp4")

    assert pathalias.needed({"refs": [{"path": "C:/素材/b.png"}]}, None)
    assert pathalias.needed({"firstFrame": "C:/素材/首.png"}, None)
    assert pathalias.needed({"lastFrame": "C:/素材/尾.png"}, None)
    # A non-ASCII audio path only matters in ``file`` mode.
    assert not pathalias.needed({"audio": {"mode": "generate", "path": "C:/素材/a.wav"}}, None)
    assert pathalias.needed({"audio": {"mode": "file", "path": "C:/素材/a.wav"}}, None)
    assert pathalias.needed({"inpaint": {"canvas": "C:/素材/c.png"}}, None)
    assert pathalias.needed({"inpaint": {"mask": "C:/素材/m.png"}}, None)
    assert pathalias.needed({}, "C:/输出/成片.mp4")
    assert not pathalias.needed({"refs": []}, "C:/out/clip.mp4")


# -- workspace resolution ----------------------------------------------
def test_scratch_root_skips_non_ascii_candidates(tmp_path: Path) -> None:
    cn = tmp_path / "临时目录"
    ascii_dir = tmp_path / "scratch"
    root = pathalias.scratch_root([cn, ascii_dir])
    assert root == ascii_dir
    assert ascii_dir.is_dir()


def test_scratch_root_returns_none_when_nothing_is_usable(tmp_path: Path) -> None:
    assert pathalias.scratch_root([tmp_path / "中文"]) is None


# -- plan ---------------------------------------------------------------
def test_plan_rewrites_inputs_and_output(tmp_path: Path) -> None:
    spec, asset, destination = _cn_spec(tmp_path)
    alias = pathalias.plan(
        spec, job_id=JOB_ID, destination=destination, root=tmp_path / "alias"
    )
    assert alias is not None
    ref_path = alias.spec["refs"][0]["path"]
    assert pathalias.is_ascii(ref_path), ref_path
    # The same source used twice only gets one stand-in.
    assert alias.spec["firstFrame"] == ref_path
    assert Path(ref_path).read_bytes() == asset.read_bytes()
    assert alias.output is not None and pathalias.is_ascii(alias.output)
    assert Path(alias.output).suffix == ".mp4"

    record = alias.record
    assert record is not None
    assert record["root"] == str(tmp_path / "alias" / JOB_ID)
    assert record["destination"] == destination
    assert record["inputs"] == 1
    # The caller's spec is never mutated in place.
    assert spec["refs"][0]["path"] == str(asset)
    assert spec["output"]["name"] == "成片.mp4"


def test_plan_is_a_noop_for_ascii_paths(tmp_path: Path) -> None:
    spec = {"refs": [{"path": str(_media(tmp_path / "in" / "a.png"))}]}
    assert pathalias.plan(spec, job_id=JOB_ID, destination=None, root=tmp_path / "alias") is None
    assert not (tmp_path / "alias").exists()


def test_plan_prefers_a_link_and_falls_back_to_a_copy(tmp_path: Path, monkeypatch) -> None:
    spec, _asset, destination = _cn_spec(tmp_path)

    def broken_link(*_args, **_kwargs):
        raise OSError("cross-volume")

    monkeypatch.setattr(pathalias.os, "link", broken_link)
    alias = pathalias.plan(
        spec, job_id=JOB_ID, destination=destination, root=tmp_path / "alias"
    )
    assert alias is not None
    copied = Path(alias.spec["refs"][0]["path"])
    assert copied.is_file()
    # Deleted by ``finalize``/``cleanup``; a copy must not touch the original.
    copied.unlink()
    assert _asset.is_file()


def test_plan_raises_without_an_ascii_scratch(tmp_path: Path) -> None:
    spec, _asset, destination = _cn_spec(tmp_path)
    with pytest.raises(pathalias.AliasError):
        pathalias.plan(spec, job_id=JOB_ID, destination=destination, root=None)


def test_plan_raises_for_a_missing_asset(tmp_path: Path) -> None:
    spec = {
        "refs": [{"path": str(tmp_path / "素材" / "不存在.png")}],
        "output": {"dir": str(tmp_path / "out"), "name": "x.mp4"},
    }
    with pytest.raises(pathalias.AliasError) as info:
        pathalias.plan(spec, job_id=JOB_ID, destination=None, root=tmp_path / "alias")
    assert "不存在" in str(info.value)
    # The half-built workspace is removed again.
    assert not (tmp_path / "alias" / JOB_ID).exists()


# -- finalize / cleanup -------------------------------------------------
def test_finalize_moves_the_render_to_the_real_destination(tmp_path: Path) -> None:
    spec, _asset, destination = _cn_spec(tmp_path)
    alias = pathalias.plan(
        spec, job_id=JOB_ID, destination=destination, root=tmp_path / "alias"
    )
    assert alias is not None and alias.output
    Path(alias.output).write_bytes(b"render")

    moved, leftover = pathalias.finalize(alias.record)
    assert leftover is None
    assert moved == Path(destination)
    assert Path(destination).read_bytes() == b"render"

    pathalias.cleanup(alias.record, JOB_ID)
    assert not Path(alias.record["root"]).exists()


def test_finalize_keeps_the_workspace_when_the_move_fails(tmp_path: Path, monkeypatch) -> None:
    spec, _asset, destination = _cn_spec(tmp_path)
    alias = pathalias.plan(
        spec, job_id=JOB_ID, destination=destination, root=tmp_path / "alias"
    )
    assert alias is not None and alias.output
    Path(alias.output).write_bytes(b"render")

    def refuse(*_args, **_kwargs):
        raise OSError("sharing violation")

    monkeypatch.setattr(pathalias.os, "replace", refuse)
    monkeypatch.setattr(pathalias.shutil, "copy2", refuse)
    moved, leftover = pathalias.finalize(alias.record)

    assert moved is None
    assert leftover == Path(alias.output)
    assert leftover.is_file()
    # ``cleanup`` itself only knows about the directory, so the runner is the
    # one that must keep it alive while an artefact still points inside it.
    assert pathalias.cleanup(alias.record, JOB_ID) is None
    assert not Path(alias.record["root"]).exists() or not leftover.exists()


def test_finalize_without_an_aliased_output_is_a_noop(tmp_path: Path) -> None:
    assert pathalias.finalize(None) == (None, None)
    assert pathalias.finalize({"root": str(tmp_path / "alias"), "output": None}) == (None, None)


def test_cleanup_ignores_foreign_directories(tmp_path: Path) -> None:
    keep = tmp_path / "keep"
    keep.mkdir()
    pathalias.cleanup({"root": str(keep), "output": None}, JOB_ID)
    assert keep.is_dir()


def test_prune_only_drops_workspaces_of_unknown_jobs(tmp_path: Path) -> None:
    root = tmp_path / "alias"
    live = root / "20260101-120000-aaaaaaaa"
    dead = root / "20260101-120000-bbbbbbbb"
    for item in (live, dead):
        item.mkdir(parents=True)
        old = 0  # 1970: far past PRUNE_MIN_AGE_S
        os.utime(item, (old, old))

    removed = pathalias.prune(root, lambda job_id: job_id.endswith("aaaaaaaa"))
    assert removed == 1
    assert live.is_dir()
    assert not dead.exists()


# -- output-directory enumeration (Win32 1113) --------------------------
# tela auto-increments a taken output name by *enumerating the directory* and
# converting every entry to the ANSI code page. A sibling whose name the code
# page cannot represent aborts the render before the first frame with
# ``No mapping for the Unicode character exists in the target multi-byte code
# page.`` (ERROR_NO_UNICODE_TRANSLATION). These tests pin the two conditions
# that decide whether the alias layer has to step in.
def test_ansi_representable_is_not_the_same_as_ascii() -> None:
    assert pathalias.ansi_representable("out.mp4")
    assert pathalias.ansi_representable("")
    # Chinese maps in a CP936 locale and must keep the ASCII fast path off.
    assert pathalias.ansi_representable("成片.mp4")
    # These have no mapping in any of the code pages tela can run under.
    assert not pathalias.ansi_representable("🦊.mp4")
    assert not pathalias.ansi_representable("\ufffd\ufffd.mp4")
    assert not pathalias.ansi_representable("\U00020000.mp4")


def test_output_isolation_needs_both_a_taken_target_and_an_odd_sibling(
    tmp_path: Path,
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    destination = str(out / "ok.mp4")
    # Nothing in the directory: a plain render is fine.
    assert not pathalias.output_needs_isolation(destination)
    assert not pathalias.output_needs_isolation(None)

    # A mappable sibling is harmless even though the target is taken.
    (out / "ok.mp4").write_bytes(b"old")
    (out / "成片.mp4").write_bytes(b"old")
    assert not pathalias.output_needs_isolation(destination)

    # An unmappable name flips it, and stays flipped whether or not the target
    # is currently taken (a queued job may race another writer).
    (out / "🦊.mp4").write_bytes(b"old")
    assert pathalias.output_needs_isolation(destination)
    (out / "ok.mp4").unlink()
    assert pathalias.output_needs_isolation(destination)


def test_needed_diverts_an_all_ascii_spec_for_the_enumeration_trap(
    tmp_path: Path,
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "🦊.mp4").write_bytes(b"old")
    spec = {"refs": [{"path": str(tmp_path / "in" / "a.png")}]}
    destination = str(out / "ok.mp4")
    assert not pathalias.needed(spec, None)
    assert pathalias.needed(spec, destination)

    # With a clean directory the ASCII spec keeps its no-op path.
    clean = tmp_path / "clean"
    clean.mkdir()
    assert not pathalias.needed(spec, str(clean / "ok.mp4"))


def test_plan_isolates_an_ascii_destination_next_to_an_odd_sibling(
    tmp_path: Path,
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "ok.mp4").write_bytes(b"old")
    (out / "🦊.mp4").write_bytes(b"old")
    destination = str(out / "ok.mp4")
    spec = {"refs": [{"path": str(_media(tmp_path / "in" / "a.png"))}]}

    alias = pathalias.plan(
        spec, job_id=JOB_ID, destination=destination, root=tmp_path / "alias"
    )
    assert alias is not None
    assert alias.output is not None
    # The render no longer touches the user's directory at all.
    assert pathalias.is_ascii(alias.output)
    assert Path(alias.output).parent == tmp_path / "alias" / JOB_ID
    assert Path(alias.output).name == "out.mp4"

    Path(alias.output).write_bytes(b"render")
    moved, leftover = pathalias.finalize(alias.record)
    assert leftover is None
    assert moved == Path(destination)
    assert Path(destination).read_bytes() == b"render"


def test_plan_falls_back_to_a_direct_render_without_a_scratch_root(
    tmp_path: Path,
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "🦊.mp4").write_bytes(b"old")
    destination = str(out / "ok.mp4")
    spec = {"refs": [{"path": str(_media(tmp_path / "in" / "a.png"))}]}

    # Nothing in this spec is unmappable, so losing the workspace must not turn
    # a renderable job into a hard failure — it only restores the old behaviour.
    assert pathalias.plan(spec, job_id=JOB_ID, destination=destination, root=None) is None

    # A genuinely non-ASCII input still has to fail loudly.
    cn = {"refs": [{"path": str(_media(tmp_path / "素材" / "a.png"))}]}
    with pytest.raises(pathalias.AliasError):
        pathalias.plan(cn, job_id=JOB_ID, destination=destination, root=None)


# -- command helper ------------------------------------------------------
def test_default_output_path_uses_the_fallback_directory() -> None:
    spec = {
        "mode": "i2v",
        "output": {"dir": "", "nameTemplate": "", "frames": 73, "seed": 42},
        "sampling": {"steps": 4, "sampler": "euler"},
    }
    assert default_output_path(spec) is None
    resolved = default_output_path(spec, fallback_dir="C:/Users/x/tela-output")
    assert resolved == str(Path("C:/Users/x/tela-output") / "i2v_42.mp4")
    # An explicit directory always wins over the fallback.
    spec["output"]["dir"] = "D:/renders"
    assert default_output_path(spec, fallback_dir="C:/Users/x/tela-output") == str(
        Path("D:/renders") / "i2v_42.mp4"
    )
