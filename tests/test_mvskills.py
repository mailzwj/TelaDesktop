"""MV storyboard specs: user-authored layer on top of the bundled guide."""

from __future__ import annotations

from pathlib import Path

import pytest

from app import mv_prompt
from app.mv_prompt import build_mv_messages
from app.mvskills import BUILTIN_ID, MvSkillError, MvSkillStore


def _messages(tmp_path: Path, **kwargs):
    return build_mv_messages(
        song_name="测试歌",
        singer_name="网络歌手",
        style="抒情",
        lyrics="[00:01.000] 第一句\n[00:05.500] 第二句",
        duration_s=12.0,
        image={"data": b"\x89PNG\r\n\x1a\npayload", "mime": "image/png"},
        image_name="singer.png",
        **kwargs,
    )


def _system_text(messages) -> str:
    return "\n".join(str(item.get("content") or "") for item in messages if item.get("role") == "system")


def test_list_includes_builtin_first(tmp_path: Path) -> None:
    store = MvSkillStore(tmp_path)
    items = store.list()
    assert items[0]["id"] == BUILTIN_ID
    assert items[0]["builtin"] is True


def test_save_read_update_delete(tmp_path: Path) -> None:
    store = MvSkillStore(tmp_path)
    saved = store.save(None, title="节奏偏好", text="每个分镜 2–3 秒，避免长镜头。")
    assert saved["id"] == "spec-1" or saved["id"].startswith("spec")
    text = store.read_text(saved["id"])
    assert "节奏偏好" in text and "2–3 秒" in text
    listed = {item["id"] for item in store.list()}
    assert saved["id"] in listed

    again = store.save(saved["id"], title="节奏偏好", text="每个分镜 1.5 秒。")
    assert again["id"] == saved["id"]
    assert "1.5 秒" in store.read_text(saved["id"])

    assert store.delete(saved["id"]) is True
    with pytest.raises(MvSkillError) as exc:
        store.get(saved["id"])
    assert exc.value.code == "MV_SKILL_NOT_FOUND"


def test_edit_keeps_new_title_and_description(tmp_path: Path) -> None:
    """Editing the title must not be overridden by the body's old H1."""
    store = MvSkillStore(tmp_path)
    saved = store.save(None, title="旧标题", text="## 规则\n\n- 每镜 3 秒。")
    assert saved["title"] == "旧标题"

    updated = store.save(saved["id"], title="新标题", text="## 规则\n\n- 每镜 2 秒。", description="改过的说明")
    assert updated["id"] == saved["id"]
    assert updated["title"] == "新标题"
    assert updated["description"] == "改过的说明"

    reread = store.get(saved["id"])
    assert reread["title"] == "新标题"
    assert reread["description"] == "改过的说明"
    assert "2 秒" in reread["text"]
    # The H1 is rewritten, and the original "## 规则" heading survives.
    assert reread["text"].startswith("# 新标题")
    assert "## 规则" in reread["text"]
    listed = {item["id"]: item for item in store.list()}
    assert listed[saved["id"]]["title"] == "新标题"


def test_delete_removes_sidecar_metadata(tmp_path: Path) -> None:
    store = MvSkillStore(tmp_path)
    saved = store.save(None, title="节奏偏好", text="每镜 2 秒。", description="备注")
    assert (tmp_path / f"{saved['id']}.json").is_file()
    store.delete(saved["id"])
    assert not (tmp_path / f"{saved['id']}.json").exists()


def test_cjk_title_does_not_collapse_to_stub_id(tmp_path: Path) -> None:
    store = MvSkillStore(tmp_path)
    first = store.save(None, title="测试规范 A", text="规则一。")
    second = store.save(None, title="1. 角色设定", text="规则二。")
    assert first["id"] == "spec"
    assert second["id"] == "spec-2"
    assert store.get(first["id"])["title"] == "测试规范 A"


def test_builtin_is_read_only_and_not_injected(tmp_path: Path) -> None:
    store = MvSkillStore(tmp_path)
    assert store.read_text(BUILTIN_ID) == ""
    with pytest.raises(MvSkillError) as exc:
        store.save(BUILTIN_ID, title="改动内置", text="x")
    assert exc.value.code == "MV_SKILL_BUILTIN_READONLY"
    with pytest.raises(MvSkillError):
        store.delete(BUILTIN_ID)


def test_size_and_body_validation(tmp_path: Path) -> None:
    store = MvSkillStore(tmp_path)
    with pytest.raises(MvSkillError) as exc:
        store.save(None, title="空", text="   ")
    assert exc.value.code == "MV_SKILL_INVALID"
    with pytest.raises(MvSkillError) as exc:
        store.save(None, title="超大", text="x" * (64 * 1024 + 1))
    assert exc.value.code == "MV_SKILL_TOO_LARGE"
    with pytest.raises(MvSkillError) as exc:
        store.save(None, title="", text="正文")
    assert exc.value.code == "MV_SKILL_INVALID"


def test_import_markdown_uses_first_heading(tmp_path: Path) -> None:
    source = tmp_path / "my-spec.md"
    source.write_text("# 品牌露出规则\n\n每首歌至少 2 个分镜出现品牌色。\n", encoding="utf-8")
    store = MvSkillStore(tmp_path / "skills")
    imported = store.import_file(source)
    assert imported["title"] == "品牌露出规则"
    assert "品牌色" in store.read_text(imported["id"])

    bad = tmp_path / "spec.json"
    bad.write_text("{}", encoding="utf-8")
    with pytest.raises(MvSkillError) as exc:
        store.import_file(bad)
    assert exc.value.code == "MV_SKILL_INVALID"


def test_build_messages_without_extra_unchanged(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(mv_prompt, "load_mv_skill", lambda: "BUNDLED-GUIDE-MARKER")
    monkeypatch.setattr(mv_prompt, "load_skill", lambda target, compact=False: "REF2VA-MARKER")
    system = _system_text(_messages(tmp_path))
    assert "BUNDLED-GUIDE-MARKER" in system
    assert "REF2VA-MARKER" in system
    assert "house rules" not in system


def test_build_messages_appends_extra_after_bundled(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(mv_prompt, "load_mv_skill", lambda: "BUNDLED-GUIDE-MARKER")
    monkeypatch.setattr(mv_prompt, "load_skill", lambda target, compact=False: "REF2VA-MARKER")
    system = _system_text(
        _messages(tmp_path, extra_skill="HOUSE-RULE-MARKER", extra_skill_name="节奏偏好")
    )
    assert system.index("BUNDLED-GUIDE-MARKER") < system.index("HOUSE-RULE-MARKER")
    assert system.index("HOUSE-RULE-MARKER") < system.index("REF2VA-MARKER")
    assert "节奏偏好" in system
