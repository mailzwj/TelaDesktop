from __future__ import annotations

import json
import struct
from pathlib import Path

from app.models import (
    ModelCatalog,
    engine_model_value,
    find_model,
    lora_targets_adaln,
    missing_models,
    scan_models,
)
from app.spec import prepare_spec


def _touch(path: Path, size: int = 16) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def test_scan_groups_models_by_role(tmp_path: Path) -> None:
    _touch(tmp_path / "diffusion_models" / "minimax_h3_int4.safetensors")
    _touch(tmp_path / "vae" / "image_vae.safetensors")
    _touch(tmp_path / "loras" / "swap.safetensors")
    catalog = scan_models(tmp_path)
    assert catalog["count"] == 3
    assert catalog["roles"]["diffusion"][0]["precision"] == "int4"
    assert catalog["roles"]["diffusion"][0]["quant"] == "w4a8"


def test_find_model_matches_name_and_absolute_path(tmp_path: Path) -> None:
    model = _touch(tmp_path / "diffusion_models" / "h3.safetensors")
    catalog = scan_models(tmp_path)
    assert find_model(catalog, "h3.safetensors", "diffusion")["path"] == str(model)
    assert find_model(catalog, str(model), "diffusion")["name"] == "h3.safetensors"
    assert engine_model_value(find_model(catalog, "h3.safetensors", "diffusion")) == "h3.safetensors"


def test_missing_models_reports_checkpoint_lora_and_vae(tmp_path: Path) -> None:
    catalog = scan_models(tmp_path)
    spec, _ = prepare_spec(
        {
            "mode": "image-16mp",
            "model": {
                "checkpoint": "missing_dit.safetensors",
                "loras": [{"path": "missing_lora.safetensors"}],
                "imageVae": "missing_vae.safetensors",
            },
        }
    )
    missing = missing_models(spec, catalog)
    fields = {item["field"] for item in missing}
    assert fields == {"model.checkpoint", "model.loras.0.path", "model.imageVae"}


def test_model_catalog_reuses_cache(tmp_path: Path) -> None:
    catalog = ModelCatalog(lambda: tmp_path)
    first = catalog.scan()
    second = catalog.scan()
    assert first is second
    _touch(tmp_path / "loras" / "new.safetensors")
    refreshed = catalog.scan(refresh=True)
    assert refreshed["count"] == 1


def test_scan_merges_secondary_root_and_tags_origin(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    borrowed = tmp_path / "borrowed"
    _touch(primary / "diffusion_models" / "a.safetensors")
    _touch(borrowed / "diffusion_models" / "nested" / "b.safetensors")
    catalog = scan_models([primary, borrowed])
    assert catalog["root"] == str(primary)
    assert catalog["roots"] == [str(primary), str(borrowed)]
    names = [item["name"] for item in catalog["roles"]["diffusion"]]
    assert names == ["a.safetensors", "b.safetensors"]
    by_name = {item["name"]: item for item in catalog["roles"]["diffusion"]}
    assert by_name["a.safetensors"]["isPrimary"] is True
    assert by_name["b.safetensors"]["isPrimary"] is False
    assert by_name["b.safetensors"]["root"] == str(borrowed)
    assert by_name["b.safetensors"]["relPath"] == "diffusion_models/nested/b.safetensors"


def test_engine_resolvable_marks_only_top_level_primary_files(tmp_path: Path) -> None:
    """The scan recurses; the engine does not. The flag must follow the engine."""
    primary = tmp_path / "primary"
    borrowed = tmp_path / "borrowed"
    _touch(primary / "text_encoders" / "top.safetensors")
    _touch(primary / "text_encoders" / "sub" / "deep.safetensors")
    _touch(borrowed / "text_encoders" / "other.safetensors")
    catalog = scan_models([primary, borrowed])
    flags = {i["relPath"]: i["engineResolvable"] for i in catalog["roles"]["text_encoder"]}
    assert flags["text_encoders/top.safetensors"] is True
    assert flags["text_encoders/sub/deep.safetensors"] is False
    # Borrowed roots never count, even at the right depth.
    assert flags["text_encoders/other.safetensors"] is False


def test_engine_loadable_flags_dit_without_adaln_table(tmp_path: Path) -> None:
    """A schema-less header must not be reported as a broken checkpoint.

    tela needs ``adaln_t_table``; ComfyUI exports carry ``time_embedder`` and
    ``comfy_quant`` instead. Files whose header cannot be parsed stay unknown.
    """
    tela_dir = tmp_path / "tela"
    comfy_dir = tmp_path / "comfy"
    tela_dir.mkdir()
    comfy_dir.mkdir()

    def write(path: Path, keys: list[str], quant: dict | None = None) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        entries = {k: {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]} for k in keys}
        payload = b"\0\0"
        if quant is not None:
            raw_quant = json.dumps(quant).encode()
            # Data region holds the 2 zero bytes for the dummy tensor, then the
            # comfy_quant JSON that the probe has to read.
            entries["blocks.0.attn.qkv_proj.comfy_quant"] = {
                "dtype": "U8",
                "shape": [len(raw_quant)],
                "data_offsets": [2, 2 + len(raw_quant)],
            }
            payload = b"\0\0" + raw_quant
        header = json.dumps(entries).encode()
        path.write_bytes(struct.pack("<Q", len(header)) + header + payload)

    good_quant = {"format": "int8_tensorwise", "convrot": True, "convrot_groupsize": 256}
    bad_quant = {"format": "int8_tensorwise", "orig_dtype": "torch.bfloat16", "per_row": True}

    write(tela_dir / "diffusion_models" / "good.safetensors", ["adaln_t_table", "blocks.0.attn.qkv_proj.weight"])
    write(comfy_dir / "diffusion_models" / "bad.safetensors", ["model.diffusion_model.time_embedder.weight"])
    # Right tensor layout but a quant scheme tela rejects (Sulphur_3's shape).
    write(
        comfy_dir / "diffusion_models" / "sulphur.safetensors",
        ["adaln_t_table", "blocks.0.attn.qkv_proj.weight"],
        quant=bad_quant,
    )
    write(
        comfy_dir / "diffusion_models" / "convrot.safetensors",
        ["adaln_t_table", "blocks.0.attn.qkv_proj.weight"],
        quant=good_quant,
    )
    (comfy_dir / "diffusion_models").mkdir(parents=True, exist_ok=True)
    (comfy_dir / "diffusion_models" / "junk.safetensors").write_bytes(b"not a safetensors file")

    catalog = scan_models([tela_dir, comfy_dir])
    flags = {i["name"]: i.get("engineLoadable") for i in catalog["roles"]["diffusion"]}
    assert flags["good.safetensors"] is True
    assert flags["bad.safetensors"] is False
    # Passing the tensor-layout test is not enough: the quant descriptor matters.
    assert flags["sulphur.safetensors"] is False
    assert flags["convrot.safetensors"] is True
    assert flags["junk.safetensors"] is None


def test_unpruned_comfy_checkpoint_is_loadable(tmp_path: Path) -> None:
    """Comfy-Org's unpruned H3 set loads from tela 0.5.21 (rank-8 AdaLN).

    The engine's probe is "no ``adaln_t_table`` + a full ``time_embedder``"
    plus the non-block tensors a complete checkpoint carries. A partial export
    with only ``time_embedder`` must stay unsupported.
    """
    root = tmp_path / "models"

    def write(path: Path, keys: list[str]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        entries = {k: {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]} for k in keys}
        header = json.dumps(entries).encode()
        path.write_bytes(struct.pack("<Q", len(header)) + header + b"\0\0")

    write(
        root / "diffusion_models" / "unpruned.safetensors",
        [
            "model.diffusion_model.time_embedder.proj_in.weight",
            "model.diffusion_model.token_refiner.final_norm.weight",
            "model.diffusion_model.condition_proj.weight",
        ],
    )
    write(
        root / "diffusion_models" / "partial.safetensors",
        ["model.diffusion_model.time_embedder.proj_in.weight"],
    )

    catalog = scan_models(root)
    entries = {item["name"]: item for item in catalog["roles"]["diffusion"]}
    assert entries["unpruned.safetensors"]["ditLayout"] == "unpruned"
    assert entries["unpruned.safetensors"]["engineLoadable"] is True
    assert entries["partial.safetensors"]["ditLayout"] == "unsupported"
    assert entries["partial.safetensors"]["engineLoadable"] is False


def test_lora_targets_adaln_reads_only_the_header(tmp_path: Path) -> None:
    """AdaLN-targeting LoRAs cannot fold onto an unpruned checkpoint."""
    root = tmp_path / "loras"
    root.mkdir()

    def write(name: str, keys: list[str]) -> Path:
        path = root / name
        entries = {k: {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]} for k in keys}
        header = json.dumps(entries).encode()
        path.write_bytes(struct.pack("<Q", len(header)) + header + b"\0\0")
        return path

    adaln = write("adaln.safetensors", ["blocks.0.adaln_proj.linear.lora_A.weight"])
    plain = write("plain.safetensors", ["blocks.0.attn.qkv_proj.lora_A.weight"])
    assert lora_targets_adaln(adaln) is True
    assert lora_targets_adaln(plain) is False
    assert lora_targets_adaln(root / "missing.safetensors") is None


def test_absolute_path_still_returns_catalog_metadata(tmp_path: Path) -> None:
    """find_model must not replace a catalog entry with a bare synthetic dict.

    Losing ``engineLoadable`` here silently disabled the unloadable-checkpoint
    rule for every absolute path the dropdown writes.
    """
    root = tmp_path / "root"
    _touch(root / "diffusion_models" / "dit.safetensors")
    catalog = scan_models(root)
    item = find_model(catalog, str(root / "diffusion_models" / "dit.safetensors"), "diffusion")
    assert item is not None
    assert item["relPath"] == "diffusion_models/dit.safetensors"
    assert item["isPrimary"] is True
    assert "engineResolvable" in item


def test_primary_root_wins_when_both_roots_share_a_name(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    borrowed = tmp_path / "borrowed"
    _touch(primary / "diffusion_models" / "same.safetensors")
    _touch(borrowed / "diffusion_models" / "same.safetensors")
    catalog = scan_models([primary, borrowed])
    first = catalog["roles"]["diffusion"][0]
    assert first["root"] == str(primary)
    assert find_model(catalog, "same.safetensors", "diffusion")["root"] == str(primary)


def test_scan_keeps_duplicate_roots_out(tmp_path: Path) -> None:
    _touch(tmp_path / "vae" / "v.safetensors")
    catalog = scan_models([tmp_path, tmp_path, ""])
    assert catalog["roots"] == [str(tmp_path)]
    assert catalog["count"] == 1


def test_nested_relative_checkpoint_is_not_engine_resolvable(tmp_path: Path) -> None:
    """The engine joins the value onto <root>/<role dir> without recursing."""
    nested = _touch(tmp_path / "diffusion_models" / "minimax" / "h3.safetensors")
    catalog = scan_models(tmp_path)
    spec, _ = prepare_spec({"mode": "t2v", "model": {"checkpoint": "h3.safetensors"}})
    missing = missing_models(spec, catalog)
    assert [item["reason"] for item in missing] == ["relative"]

    # The absolute path is what the dropdown now writes, and it resolves.
    spec, _ = prepare_spec({"mode": "t2v", "model": {"checkpoint": str(nested)}})
    assert missing_models(spec, catalog) == []


def test_scan_groups_latent_upscaler_models(tmp_path: Path) -> None:
    name = "minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors"
    _touch(tmp_path / "latent_upscale_models" / name)
    catalog = scan_models(tmp_path)

    assert catalog["roles"]["latent_upscaler"][0]["name"] == name
    assert catalog["roles"]["latent_upscaler"][0]["role"] == "latent_upscaler"
    assert catalog["roleLabels"]["latent_upscaler"] == "潜空间放大器"


def test_top_level_file_in_secondary_root_is_not_engine_resolvable(tmp_path: Path) -> None:
    """A bare name in a merged root is still outside TELA_MODELS."""
    primary = tmp_path / "primary"
    borrowed = tmp_path / "borrowed"
    primary.mkdir()
    external = _touch(borrowed / "diffusion_models" / "h3.safetensors")
    catalog = scan_models([primary, borrowed])
    spec, _ = prepare_spec({"mode": "t2v", "model": {"checkpoint": "h3.safetensors"}})
    assert [item["reason"] for item in missing_models(spec, catalog)] == ["relative"]

    spec, _ = prepare_spec({"mode": "t2v", "model": {"checkpoint": str(external)}})
    assert missing_models(spec, catalog) == []
    entry = find_model(catalog, "h3.safetensors", "diffusion")
    assert engine_model_value(entry) == str(external)


def _write_safetensors(path: Path, keys: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    entries = {key: {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]} for key in keys}
    header = json.dumps(entries).encode()
    path.write_bytes(struct.pack("<Q", len(header)) + header + b"\0\0")


def test_read_checkpoint_family_detects_ideogram4_for_all_prefixes(tmp_path: Path) -> None:
    from app.models import read_checkpoint_family

    for index, prefix in enumerate(("", "model.diffusion_model.", "diffusion_model.")):
        path = tmp_path / f"ideogram{index}.safetensors"
        _write_safetensors(
            path,
            [prefix + "embed_image_indicator.weight", prefix + "input_proj.weight"],
        )
        assert read_checkpoint_family(path) == "ideogram4"

    h3 = tmp_path / "h3.safetensors"
    _write_safetensors(h3, ["adaln_t_table"])
    assert read_checkpoint_family(h3) == "h3"

    junk = tmp_path / "junk.safetensors"
    junk.write_bytes(b"not a safetensors file")
    assert read_checkpoint_family(junk) is None


def test_scan_marks_ideogram_checkpoints_and_keeps_h3_layout(tmp_path: Path) -> None:
    root = tmp_path / "models"
    _write_safetensors(
        root / "diffusion_models" / "ideogram_4.6_int8_convrot.safetensors",
        [
            "model.diffusion_model.embed_image_indicator.weight",
            "model.diffusion_model.input_proj.weight",
        ],
    )
    _write_safetensors(root / "diffusion_models" / "h3.safetensors", ["adaln_t_table"])

    catalog = scan_models(root)
    by_name = {item["name"]: item for item in catalog["roles"]["diffusion"]}
    ideogram = by_name["ideogram_4.6_int8_convrot.safetensors"]
    assert ideogram["modelFamily"] == "ideogram4"
    assert ideogram["ditLayout"] == "ideogram4"
    assert ideogram["engineLoadable"] is True
    h3 = by_name["h3.safetensors"]
    assert h3["modelFamily"] == "h3"
    assert h3["ditLayout"] == "pruned"


def test_read_checkpoint_family_edge_cases(tmp_path: Path) -> None:
    from app.models import read_checkpoint_family, read_dit_layout

    partial = tmp_path / "partial.safetensors"
    _write_safetensors(partial, ["embed_image_indicator.weight"])
    assert read_checkpoint_family(partial) == "h3"

    metadata = {
        "__metadata__": {"format": "pt"},
        "embed_image_indicator.weight": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]},
        "input_proj.weight": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]},
    }
    header = json.dumps(metadata).encode()
    with_metadata = tmp_path / "with_metadata.safetensors"
    with_metadata.write_bytes(struct.pack("<Q", len(header)) + header + b"\0\0")
    assert read_checkpoint_family(with_metadata) == "ideogram4"

    for index, raw in enumerate((b"[]", b'"x"')):
        non_object = tmp_path / f"non_object{index}.safetensors"
        non_object.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\0\0")
        assert read_checkpoint_family(non_object) is None
        assert read_dit_layout(non_object) is None

    assert read_checkpoint_family(tmp_path / "missing.safetensors") is None


def test_scan_records_unknown_family_for_unreadable_header(tmp_path: Path) -> None:
    root = tmp_path / "models"
    junk = root / "diffusion_models" / "junk.safetensors"
    junk.parent.mkdir(parents=True, exist_ok=True)
    junk.write_bytes(b"not a safetensors file")
    raw = b"[]"
    non_object = root / "diffusion_models" / "non_object.safetensors"
    non_object.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\0\0")

    entries = {item["name"]: item for item in scan_models(root)["roles"]["diffusion"]}
    for name in ("junk.safetensors", "non_object.safetensors"):
        assert entries[name]["modelFamily"] is None
        assert entries[name]["ditLayout"] is None
        assert entries[name]["engineLoadable"] is None
