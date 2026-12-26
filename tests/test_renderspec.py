import json
import struct
import zlib
from pathlib import Path

import pytest

from app import renderspec
from app.command import format_latent_upscaler
from app.spec import prepare_spec


def _png_with_tela(payload: str) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"tEXt", b"tela\x00" + payload.encode("utf-8"))
    )


def test_to_app_spec_maps_a_real_t2v_payload() -> None:
    fixture = Path(__file__).parent / "fixtures" / "renderspec-0.5.22-t2v.json"
    raw = json.loads(fixture.read_text(encoding="utf-8"))

    spec, issues = renderspec.to_app_spec(raw)

    assert not issues
    assert spec["mode"] == "t2v"
    assert spec["prompt"]["text"].startswith("A red ball")
    assert spec["model"]["checkpoint"].endswith("minimax_h3_hybrid_fl2va_ref2va_b25-49-int4.safetensors")
    assert spec["output"]["width"] == 320
    assert spec["output"]["height"] == 320
    assert spec["output"]["frames"] == 10
    assert spec["output"]["seed"] == 42
    assert spec["sampling"] == {"sampler": "euler", "steps": "4", "cfg": 1.0, "shift": "", "knots": ""}
    assert spec["engine"]["version"] == "0.5.22"


def test_to_app_spec_parses_refs_loras_audio_and_quant() -> None:
    raw = {
        "prompt": "Use <Picture 1>.",
        "frames": 73,
        "width": 736,
        "height": 1024,
        "options": [
            "checkpoint=F:\\models\\a.safetensors",
            "ref=D:\\refs\\hero.png:0.92mp:prompt",
            "ref=D:\\refs\\guide.mp4",
            "lora=D:\\loras\\style.safetensors:0.8:fold",
            "audio=generate",
            "quant=dit=w4a8",
            "steps=25",
            "sampler=euler",
        ],
    }
    spec, _issues = renderspec.to_app_spec(raw)

    assert spec["mode"] == "ref2va-multi"
    assert spec["refs"] == [
        {"kind": "image", "path": "D:\\refs\\hero.png", "sizeExpr": "0.92mp", "promptOnly": True},
        {"kind": "video", "path": "D:\\refs\\guide.mp4"},
    ]
    assert spec["model"]["loras"] == [{"path": "D:\\loras\\style.safetensors", "strength": 0.8, "mode": "fold"}]
    assert spec["audio"]["mode"] == "generate"
    assert spec["quant"] == {"dit": "w4a8"}


def test_extract_reads_png_text_and_json(tmp_path: Path) -> None:
    payload = json.dumps({"prompt": "cat", "options": [], "frames": 1, "width": 64, "height": 64})
    png = tmp_path / "a.png"
    png.write_bytes(_png_with_tela(payload))

    raw, issues = renderspec.extract(png)
    assert raw is not None and raw["prompt"] == "cat"
    assert not issues

    sidecar = tmp_path / "a.json"
    sidecar.write_text(json.dumps({"spec": {"prompt": "dog"}}), encoding="utf-8")
    raw, issues = renderspec.extract(sidecar)
    assert raw == {"prompt": "dog"}
    assert not issues

    empty = tmp_path / "empty.json"
    empty.write_text("not json", encoding="utf-8")
    raw, issues = renderspec.extract(empty)
    assert raw is None
    assert issues[0]["code"] == "RENDERSPEC_PARSE_FAILED"


def test_extract_reads_safetensors_metadata(tmp_path: Path) -> None:
    metadata = {"tela": json.dumps({"prompt": "tensor", "frames": 1, "width": 32, "height": 32})}
    header = json.dumps({"__metadata__": metadata}).encode("utf-8")
    target = tmp_path / "a.safetensors"
    target.write_bytes(len(header).to_bytes(8, "little") + header)

    raw, issues = renderspec.extract(target)
    assert raw is not None and raw["prompt"] == "tensor"
    assert not issues


def test_extract_reports_missing_metadata(tmp_path: Path) -> None:
    target = tmp_path / "a.bin"
    target.write_bytes(b"x")
    raw, issues = renderspec.extract(target)
    assert raw is None
    assert issues[0]["code"] == "RENDERSPEC_MISSING"


def test_to_app_spec_maps_latent_upscaler() -> None:
    raw = {
        "prompt": "a cat",
        "frames": 73,
        "width": 960,
        "height": 544,
        "options": [
            "steps=8",
            "latent-upscaler=F:\\models\\latent_upscale_models\\up.safetensors:6+2:size=1920x1088",
        ],
    }
    spec, issues = renderspec.to_app_spec(raw)

    assert not issues
    assert spec["latentUpscale"] == {
        "enabled": True,
        "model": "F:\\models\\latent_upscale_models\\up.safetensors",
        "stage1Steps": 6,
        "scale": 2.0,
        "targetWidth": 1920,
        "targetHeight": 1088,
        "splitSigma": None,
    }


def test_to_app_spec_ignores_a_non_split_latent_upscaler() -> None:
    raw = {
        "prompt": "a cat",
        "frames": 73,
        "width": 960,
        "height": 544,
        "options": ["latent-upscaler=upscale-only.safetensors:x2"],
    }
    spec, issues = renderspec.to_app_spec(raw)

    assert spec["latentUpscale"]["enabled"] is False
    assert any(issue["code"] == "RENDERSPEC_LATENT_UPSCALE_UNSUPPORTED" for issue in issues)


@pytest.mark.parametrize("token", ["off", "none"])
def test_to_app_spec_treats_an_explicit_disable_as_clean(token: str) -> None:
    raw = {
        "prompt": "a cat",
        "frames": 73,
        "width": 960,
        "height": 544,
        "options": [f"latent-upscaler={token}"],
    }
    spec, issues = renderspec.to_app_spec(raw)

    assert issues == []
    assert spec["latentUpscale"]["enabled"] is False


def test_to_app_spec_derives_steps_from_the_latent_upscaler() -> None:
    raw = {
        "prompt": "a cat",
        "frames": 73,
        "width": 960,
        "height": 544,
        "options": ["latent-upscaler=up.safetensors:6+2:x2"],
    }
    spec, issues = renderspec.to_app_spec(raw)

    assert not issues
    assert spec["sampling"]["steps"] == "8"
    prepared, _prep_issues = prepare_spec(spec)
    assert format_latent_upscaler(prepared) == "up.safetensors:6+2:x2"


def test_parse_latent_upscaler_uses_the_rightmost_split_marker() -> None:
    token = "D:\\models\\v:6+2\\up.safetensors:6+2:x2"
    parsed = renderspec._parse_latent_upscaler(token)

    assert parsed is not None
    assert parsed["model"] == "D:\\models\\v:6+2\\up.safetensors"
    assert parsed["stage1Steps"] == 6
    assert parsed["_stage2"] == 2


def test_parse_latent_upscaler_accepts_an_uppercase_size() -> None:
    parsed = renderspec._parse_latent_upscaler("up.safetensors:6+2:size=1920X1088")

    assert parsed is not None
    assert (parsed["targetWidth"], parsed["targetHeight"]) == (1920, 1088)


def test_parse_latent_upscaler_reads_a_fractional_scale_and_split() -> None:
    parsed = renderspec._parse_latent_upscaler("up.safetensors:6+2:x2.5:split=0.35")

    assert parsed is not None
    assert parsed["scale"] == 2.5
    assert parsed["splitSigma"] == 0.35


def test_to_app_spec_maps_ideogram_snapback() -> None:
    raw = {
        "prompt": "A red ball on a wooden table",
        "frames": 1,
        "width": 1024,
        "height": 1024,
        "options": [
            "checkpoint=D:\\models\\ideogram_4.6_int8_convrot.safetensors",
            "snapback=off",
            "steps=12",
            "sampler=euler",
            "quant=dit=int8",
        ],
    }
    spec, issues = renderspec.to_app_spec(raw)

    assert not issues
    assert spec["mode"] == "ideogram"
    assert spec["output"]["frames"] == 1
    assert spec["ideogram"] == {"snapback": "off", "followRefSize": False}


def test_to_app_spec_maps_an_explicit_text_encoder() -> None:
    raw = {
        "prompt": "A cat",
        "frames": 73,
        "options": [
            "checkpoint=h3.safetensors",
            "text-encoder=D:\\comfy\\text_encoders\\qwen3vl_32b_custom.safetensors",
            "steps=25",
            "sampler=euler",
        ],
    }
    spec, _issues = renderspec.to_app_spec(raw)
    assert spec["model"]["textEncoder"] == (
        "D:\\comfy\\text_encoders\\qwen3vl_32b_custom.safetensors"
    )


def test_to_app_spec_ideogram_follows_the_reference_size() -> None:
    raw = {
        "prompt": "Make it rainy",
        "frames": 1,
        "options": [
            "checkpoint=D:\\models\\ideogram_4.6_int8_convrot.safetensors",
            "ref=D:\\refs\\a.png",
            "snapback=on",
            "steps=12",
            "sampler=euler",
        ],
    }
    spec, _issues = renderspec.to_app_spec(raw)

    assert spec["mode"] == "ideogram"
    assert spec["ideogram"] == {"snapback": "on", "followRefSize": True}


def test_to_app_spec_detects_ideogram_from_the_checkpoint_alone() -> None:
    raw = {
        "prompt": "A red ball on a wooden table",
        "frames": 1,
        "width": 1024,
        "height": 1024,
        "options": [
            "checkpoint=D:\\models\\ideogram_4.6_int8_convrot.safetensors",
            "steps=12",
            "sampler=euler",
        ],
    }
    spec, _issues = renderspec.to_app_spec(raw)

    assert spec["mode"] == "ideogram"
    assert spec["ideogram"] == {"snapback": "auto", "followRefSize": False}


def test_to_app_spec_keeps_h3_single_frame_as_an_image_mode() -> None:
    raw = {
        "prompt": "A red ball on a wooden table",
        "frames": 1,
        "width": 1024,
        "height": 1024,
        "options": [
            "checkpoint=D:\\models\\minimax_h3_singularity_int8.safetensors",
            "steps=25",
            "sampler=euler",
        ],
    }
    spec, _issues = renderspec.to_app_spec(raw)

    assert spec["mode"] == "image-4-8mp"
    assert "ideogram" not in spec
