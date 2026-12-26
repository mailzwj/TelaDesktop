"""Tests for the manifest-driven download plan (which models a spec needs)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.manifest import load_manifest, parse_manifest
from app.modelplan import missing_for_spec, required_model_ids
from app.spec import default_spec


def _manifest() -> dict:
    return parse_manifest(
        {
            "schema": 1,
            "packs": {"minimal": {"label": "m", "modelIds": ["dit-ref", "text-int4"]}},
            "models": [
                {
                    "id": "dit-ref",
                    "role": "diffusion",
                    "repo": "o/r",
                    "file": "dit/ref.safetensors",
                    "target": "diffusion_models",
                    "sizeBytes": 100,
                    "precision": "int4",
                    "modes": ["ref2va-swap"],
                },
                {
                    "id": "dit-ref-nvfp4",
                    "role": "diffusion",
                    "repo": "o/nv",
                    "file": "dit/ref-nv.safetensors",
                    "target": "diffusion_models",
                    "sizeBytes": 110,
                    "precision": "nvfp4",
                    "modes": ["ref2va-swap"],
                },
                {
                    "id": "dit-img",
                    "role": "diffusion",
                    "repo": "o/r",
                    "file": "dit/img.safetensors",
                    "target": "diffusion_models",
                    "sizeBytes": 120,
                    "precision": "int4",
                    "modes": ["image-16mp"],
                },
                {
                    "id": "text-int4",
                    "role": "text_encoder",
                    "repo": "o/r",
                    "file": "text_encoders/t-int4.safetensors",
                    "target": "text_encoders",
                    "sizeBytes": 200,
                    "precision": "int4",
                    "fixedName": True,
                },
                {
                    "id": "text-nvfp4",
                    "role": "text_encoder",
                    "repo": "o/r",
                    "file": "text_encoders/t-nvfp4.safetensors",
                    "target": "text_encoders",
                    "sizeBytes": 210,
                    "precision": "nvfp4",
                    "fixedName": True,
                },
                {
                    "id": "vae-video",
                    "role": "vae",
                    "repo": "o/r",
                    "file": "vae/video.safetensors",
                    "target": "vae",
                    "sizeBytes": 300,
                    "fixedName": True,
                },
                {
                    "id": "vae-audio",
                    "role": "vae",
                    "repo": "o/r",
                    "file": "vae/audio.safetensors",
                    "target": "vae",
                    "sizeBytes": 40,
                    "fixedName": True,
                },
                {
                    "id": "vae-image",
                    "role": "vae",
                    "repo": "o/r",
                    "file": "vae/image.safetensors",
                    "target": "vae",
                    "sizeBytes": 60,
                    "modes": ["image-16mp"],
                },
            ],
        }
    )


def _write(root: Path, rel: str, size: int = 64 * 1024 * 1024) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        handle.truncate(size)


def test_required_ids_follow_mode(tmp_path: Path) -> None:
    manifest = _manifest()
    video = required_model_ids(default_spec("ref2va-swap"), manifest)
    assert "dit-ref" in video and "dit-img" not in video
    assert "text-int4" in video and "text-nvfp4" not in video
    assert "vae-video" in video
    assert "vae-image" not in video

    image = required_model_ids(default_spec("image-16mp"), manifest)
    assert "dit-img" in image
    assert "vae-image" in image


def test_required_audio_only_when_audio_requested(tmp_path: Path) -> None:
    manifest = _manifest()
    spec = default_spec("ref2va-swap")
    spec["audio"] = {"mode": "none", "path": ""}
    assert "vae-audio" not in required_model_ids(spec, manifest)
    spec["audio"] = {"mode": "generate", "path": ""}
    assert "vae-audio" in required_model_ids(spec, manifest)


def test_chosen_checkpoint_satisfies_diffusion() -> None:
    manifest = _manifest()
    spec = default_spec("ref2va-swap")
    spec["model"]["checkpoint"] = "my-own/model.safetensors"
    assert not any(mid.startswith("dit-") for mid in required_model_ids(spec, manifest))


def test_refmod_and_quantize_need_nothing_render_side() -> None:
    manifest = _manifest()
    assert required_model_ids(default_spec("refmod"), manifest) == []
    assert required_model_ids(default_spec("quantize"), manifest) == []


def test_missing_lists_absent_files(tmp_path: Path) -> None:
    manifest = _manifest()
    spec = default_spec("ref2va-swap")
    spec["audio"] = {"mode": "none", "path": ""}
    _write(tmp_path, "diffusion_models/ref.safetensors")
    _write(tmp_path, "vae/audio.safetensors")
    plan = missing_for_spec(spec, manifest, tmp_path)
    missing_ids = [item["id"] for item in plan["missing"]]
    assert "dit-ref" not in missing_ids
    assert "text-int4" in missing_ids
    assert "vae-video" in missing_ids
    assert plan["missingBytes"] == 500
    assert len(plan["missingRequired"]) == 2


def test_negligible_placeholder_counts_as_missing(tmp_path: Path) -> None:
    manifest = _manifest()
    spec = default_spec("ref2va-swap")
    _write(tmp_path, "diffusion_models/ref.safetensors", size=1024)
    plan = missing_for_spec(spec, manifest, tmp_path)
    assert "dit-ref" in [item["id"] for item in plan["missing"]]


def test_fixed_name_alias_is_accepted(tmp_path: Path) -> None:
    """The engine also accepts its own hardcoded video-VAE filename."""
    from app.models import ENGINE_FIXED_ASSETS

    manifest = _manifest()
    spec = default_spec("ref2va-swap")
    _write(tmp_path, "diffusion_models/ref.safetensors")
    _write(tmp_path, "text_encoders/" + ENGINE_FIXED_ASSETS["text_encoder"][0])
    _write(tmp_path, "vae/" + ENGINE_FIXED_ASSETS["vae"][0])
    plan = missing_for_spec(spec, manifest, tmp_path)
    assert [item["id"] for item in plan["missing"]] == []


def test_bundled_manifest_plan_covers_a_render(tmp_path: Path) -> None:
    manifest = load_manifest(Path("resources/models/manifest.json"))
    plan = missing_for_spec(default_spec("t2v"), manifest, tmp_path)
    ids = {item["id"] for item in plan["missing"]}
    # A clean root needs the DiT, the encoder and a video VAE at minimum.
    assert "dit-fl2va-int4" in ids
    assert "text-qwen3vl-32b-int4" in ids
    assert "vae-video-int8-convrot" in ids


def test_ideogram_mode_requires_no_manifest_models() -> None:
    # P1: Ideogram weights are a manual HF download, not a manifest pack.
    assert required_model_ids(default_spec("ideogram"), _manifest()) == []


def test_explicit_text_encoder_satisfies_the_text_role() -> None:
    spec = default_spec("t2v")
    spec["model"]["textEncoder"] = "D:/comfy/text_encoders/qwen3vl_32b_custom.safetensors"
    ids = required_model_ids(spec, _manifest())
    assert "text-int4" not in ids
    assert "text-nvfp4" not in ids
