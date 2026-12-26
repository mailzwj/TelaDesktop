"""Which manifest models a spec needs, and whether they are on disk.

Heuristics on purpose: the goal is to answer "what do I still have to download
to render this?", not to model the engine's loader exactly. The three traps the
M2-K work already documented are respected:

* the engine opens the text encoder and the video VAE **by fixed filename from
  the primary root** — a copy in a borrowed ComfyUI tree does not count;
* a nested ``diffusion_models/<sub>/x.safetensors`` is only reachable through an
  absolute path, so "needs download" means "not present in the role directory";
* the image VAE is only consulted for stills (``--frames 1``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .models import ENGINE_FIXED_ASSETS, ROLE_DIRS

NEGLIGIBLE_BYTES = 8 * 1024 * 1024


def _ids(models: list[dict[str, Any]], role: str) -> list[str]:
    return [item["id"] for item in models if item.get("role") == role]


def _present(models_root: Path, entry: dict[str, Any]) -> bool:
    path = models_root / entry["target"] / entry["fileName"]
    try:
        return path.is_file() and path.stat().st_size > NEGLIGIBLE_BYTES
    except OSError:
        return False


def required_model_ids(spec: dict[str, Any], manifest: dict[str, Any]) -> list[str]:
    """Manifest ids this spec needs, in manifest order.

    Every role can be satisfied by several entries (e.g. INT4 vs NVFP4
    checkpoints, W4A8 vs NVFP4-AWQ text encoder), so a role needs *one* of its
    candidates, not all of them. A checkpoint the user already picked is
    treated as satisfied — validation owns "is it loadable".
    """
    models = manifest.get("models") or []
    mode = str(spec.get("mode") or "")
    is_image = mode in {"image-16mp", "image-4-8mp"}
    # refmod / quantize build an artefact; they do not load the render stack.
    if mode in {"refmod", "quantize"}:
        return []
    # P1: Ideogram weights are a manual Hugging Face download, not a manifest pack.
    if mode == "ideogram":
        return []
    checkpoint = str((spec.get("model") or {}).get("checkpoint") or "").strip()

    needed: list[str] = []
    # A chosen checkpoint satisfies the diffusion role whatever its file.
    if not checkpoint:
        candidates = [
            item
            for item in models
            if item.get("role") == "diffusion"
            and (not item.get("modes") or mode in item["modes"])
        ]
        # Prefer the low-VRAM INT4 variant; NVFP4 is only for Blackwell.
        candidates.sort(key=lambda item: 0 if item.get("precision") == "int4" else 1)
        if candidates:
            needed.append(candidates[0]["id"])
    explicit_text_encoder = str((spec.get("model") or {}).get("textEncoder") or "").strip()
    text = [] if explicit_text_encoder else _ids(models, "text_encoder")
    # The W4A8 encoder is the universal one; NVFP4-AWQ is Blackwell-only.
    text.sort(key=lambda mid: 0 if "nvfp4" not in mid else 1)
    if text:
        needed.append(text[0])
    video_vae = [item for item in models if item.get("role") == "vae" and "video" in item["id"]]
    if video_vae:
        needed.append(video_vae[0]["id"])
    audio = [item for item in models if item.get("role") == "vae" and "audio" in item["id"]]
    # Voice is optional at the engine level: only a spec that asks for audio
    # (``generate`` / ``forced`` / a file) needs the audio VAE at all.
    wants_audio = str((spec.get("audio") or {}).get("mode") or "none") != "none"
    if audio and wants_audio:
        needed.append(audio[0]["id"])
    if is_image:
        image = [item for item in models if item.get("role") == "vae" and "image" in item["id"]]
        if image:
            needed.append(image[0]["id"])
    order = {item["id"]: index for index, item in enumerate(models)}
    return sorted(set(needed), key=lambda mid: order.get(mid, 10**6))


def _fixed_name_satisfied(models_root: Path, role: str) -> bool:
    """Whether the engine's own hardcoded filename for ``role`` is on disk.

    Fixes the "text encoder role already satisfied" case: the user may hold
    ``qwen3vl_32b_minimax_h3_int8_convrot.safetensors``, which the engine opens
    by name even though the manifest lists the W4A8 / NVFP4-AWQ variants.
    """
    dirs = ROLE_DIRS.get(role) or ()
    for name in ENGINE_FIXED_ASSETS.get(role, ()):
        for dirname in dirs:
            candidate = models_root / dirname / name
            try:
                if candidate.is_file() and candidate.stat().st_size > NEGLIGIBLE_BYTES:
                    return True
            except OSError:
                continue
    return False


def missing_for_spec(
    spec: dict[str, Any], manifest: dict[str, Any], models_root: Path
) -> dict[str, Any]:
    """Models this spec needs that are not on disk, with their download size."""
    by_id = {item["id"]: item for item in manifest.get("models") or []}
    needed = [by_id[mid] for mid in required_model_ids(spec, manifest) if mid in by_id]
    missing: list[dict[str, Any]] = []
    for entry in needed:
        # A fixed-name role is satisfied by *any* of the engine's hardcoded
        # names, and by the exact manifest file. Text encoders and VAEs are
        # interchangeable between variants (the engine only checks size /
        # quantization at load time).
        satisfied = _present(models_root, entry)
        if entry.get("fixedName") and not satisfied:
            satisfied = _fixed_name_satisfied(models_root, entry["role"])
        if satisfied:
            continue
        missing.append(
            {
                "id": entry["id"],
                "label": entry["label"],
                "role": entry["role"],
                "fileName": entry["fileName"],
                "sizeBytes": int(entry.get("sizeBytes") or 0),
                "path": str(models_root / entry["target"] / entry["fileName"]),
                "optional": bool(entry.get("optional")),
            }
        )
    return {
        "modelIds": [entry["id"] for entry in needed],
        "missing": missing,
        "missingBytes": sum(item["sizeBytes"] for item in missing),
        "missingRequired": [item for item in missing if not item["optional"]],
    }
