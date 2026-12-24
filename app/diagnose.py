"""Map a failed render into an actionable Chinese diagnosis.

The engine reports failures as free text on stdout/stderr, so this module keeps
an ordered list of (code, message, hint, matchers) and returns the first match.
``detail`` always keeps the tail of the raw log so the user can expand it.
"""

from __future__ import annotations

from typing import Any

from .util import version_key

DETAIL_LIMIT = 4000

# Exit codes that mean "someone stopped us", not "we broke".
CANCELLED_CODES = {130, 143, 3221225786, -1073741510}

# Win32 1113 (ERROR_NO_UNICODE_TRANSLATION) surfaces through the engine as the
# plain FormatMessage text, so there is no engine-specific literal to match.
_UNICODE_PATTERNS = (
    "no mapping for the unicode character",
    "error_no_unicode_translation",
    "target multi-byte code page",
    "target multibyte code page",
)

Rule = tuple[str, str, str, tuple[str, ...]]


def _rule(
    code: str,
    message: str,
    hint: str,
    patterns: tuple[str, ...],
) -> Rule:
    return code, message, hint, patterns


RULES: tuple[Rule, ...] = (
    _rule(
        "JOB_OOM",
        "显存不足，渲染被中断",
        "降低分辨率或帧数，启用窗口（window-frames / overlap），或把 vram-budget 调到更低的档位。",
        ("out of memory", "cuda oom", "outofmemory", "cublas_status_alloc_failed"),
    ),
    _rule(
        "JOB_DISK_FULL",
        "磁盘空间不足",
        "清理输出盘或换一个输出目录；长视频单次可能写入数十 GB。",
        ("no space left", "errno 28", "disk full", "not enough space", "磁盘空间不足"),
    ),
    _rule(
        "JOB_PERMISSION",
        "文件或目录权限被拒绝",
        "换一个有写权限的输出目录，或把杀毒软件 / 文件夹保护的拦截排除。",
        ("permission denied", "permissionerror", "access is denied", "winerror 5", "拒绝访问"),
    ),
    # The engine resolves VAE / text encoder by a hard-coded filename inside
    # ``<models>/vae`` and ``<models>/text_encoders``, so a model root that only
    # borrows another tool's tree (ComfyUI, A1111, ...) fails here even though
    # the files visibly exist under a different name or quantisation. Keep this
    # ahead of JOB_MODEL_MISSING so the hint can say that.
    _rule(
        "JOB_VAE_MISSING",
        "缺少引擎要求的视频 VAE",
        "引擎只认模型根 vae 目录下它期望的那一档 VAE 文件；"
        "把对应文件放进 <模型根>/vae，或把模型根换到已含该文件的目录。"
        "复用 ComfyUI 目录时通常缺这一档量化版本。",
        ("vae decoder not found", "vae encoder not found", "video vae not found", "audio vae not found"),
    ),
    _rule(
        "JOB_TEXT_ENCODER_MISSING",
        "缺少引擎要求的文本编码器",
        "把引擎期望的文本编码器放进 <模型根>/text_encoders，或把模型根换到已含该文件的目录。",
        ("text encoder not found", "tokenizer not found", "text_encoder not found"),
    ),
    # Win32 1113 (``ERROR_NO_UNICODE_TRANSLATION``). The engine formats this
    # from a failed ``MultiByteToWideChar`` / ``WideCharToMultiByte``, which it
    # only does while enumerating the output directory to auto-increment a
    # target that is already taken — so the real cause is a *sibling file name*
    # the ANSI code page cannot represent, not the render itself. Keep this
    # ahead of the generic rules: the engine's text says nothing about paths.
    #
    # Engine 0.5.19 raises the same 1113 from a different place (the nvidia-smi
    # preflight); ``diagnose()`` splits that case out before reaching this rule.
    # 0.5.18's ``--shots`` has a third one that depends on the shot prompt text
    # only (see ``JOB_SHOTS_PROMPT_CODEPAGE``), split out the same way.
    #
    # It also has to stay ahead of JOB_STORYBOARD_SHOT_INVALID: a shot list can
    # fail on the code page first and quote the shot error further down the log.
    _rule(
        "JOB_PATH_UNENCODABLE",
        "输出目录里有引擎无法转换的文件名",
        "这个目录里存在当前系统代码页无法表示的文件名（表情符号、特殊符号等）。"
        "把输出目录换成一个干净的空目录，或重命名 / 移走那个文件后重试；"
        "也可以直接改输出文件名，让目标文件不与已有文件重名。",
        _UNICODE_PATTERNS,
    ),
    # tela quotes the number of the shot it rejected and nothing else useful
    # ("--shots: shot 3 is missing a string 'prompt'"). It has to run before
    # JOB_MODEL_MISSING: that rule matches "no such file", which a malformed
    # shot list can also produce on the next line.
    _rule(
        "JOB_STORYBOARD_SHOT_INVALID",
        "故事板里有镜头数据不完整",
        "引擎要求每个镜头都有非空 prompt。在故事板编辑器（#/tools/storyboard）里补齐提示词后重新渲染；"
        "镜头只支持 prompt / frames / seconds / seed / prompt_neg，其它字段会被丢弃。",
        ("--shots: shot ", "missing a string 'prompt'"),
    ),
    _rule(
        "JOB_MODEL_MISSING",
        "找不到所需模型文件",
        "在「设置 → 路径」确认模型根，并确认文件名与 checkpoint / LoRA / VAE 选择一致。"
        "裸文件名只会在模型根对应的角色目录下解析，不会递归子目录。",
        (
            "checkpoint not found",
            "lora not found",
            "refmod not found",
            "model not found",
            "missing model",
            "cannot find model",
            "no such file",
            "找不到模型",
        ),
    ),
    _rule(
        "JOB_GPU_KERNEL_MISSING",
        "引擎包缺少当前 GPU 的内核",
        "当前 tela 引擎没有为你的 GPU 架构编译内核。RTX 20 / GTX 16（sm_75）需用 tela 源码按 "
        "-DCMAKE_CUDA_ARCHITECTURES=75 自编译引擎，再在「设置 → 引擎」导入 zip；"
        "30/40/50 系遇到同样报错时，请重新下载完整引擎包并检查显卡与驱动。",
        ("no kernel image",),
    ),
    _rule(
        "JOB_GPU_UNSUPPORTED",
        "当前 GPU 架构不受支持",
        "tela 只支持 sm_75 / sm_86 / sm_89 / sm_120 / sm_121（RTX 20/30/40/50；GTX 16 同属 sm_75）。"
        "A100、H100 会被直接拒绝。sm_75 需使用 tela 0.5.20+，且官方发布包不含 75 内核，"
        "需按 -DCMAKE_CUDA_ARCHITECTURES=75 自编译。",
        ("compute capability", "not supported", "unsupported gpu", "sm_arch"),
    ),
    _rule(
        "JOB_DRIVER_OLD",
        "驱动版本过旧",
        "升级 NVIDIA 驱动到支持 CUDA 12.8 及以上的版本后重试。",
        ("driver version is insufficient", "cuda driver version", "driver too old", "驱动版本"),
    ),
    _rule(
        "JOB_FFMPEG_MISSING",
        "找不到 ffmpeg / ffprobe",
        "把 ffmpeg.exe / ffprobe.exe 放进系统 PATH（或在启动应用前把所在目录加到 PATH），然后重启应用。",
        ("ffmpeg not found", "ffprobe not found", "ffmpeg: not found", "找不到 ffmpeg"),
    ),
    _rule(
        "JOB_UNPRUNED_FEATURE",
        "这个功能仍然需要剪枝 checkpoint",
        "ControlNet、DWD adapter 和作用于 AdaLN 的 LoRA 都要求剪枝 H3 检查点"
        "（未剪枝的 AdaLN 权重是加载时合成的，没有可折叠/覆盖的目标）。"
        "改用剪枝版本，或先 `tela quantize` 转成剪枝格式。",
        (
            "requires a pruned",
            "adaln_proj.linear",
            "without providing adaln_t_table",
        ),
    ),
    _rule(
        "JOB_UNPRUNED_ENGINE",
        "引擎无法加载这个 checkpoint（缺 adaln_t_table）",
        "未剪枝 Comfy-Org H3 检查点需要 tela 0.5.21+（加载时把 AdaLN 投影为 rank-8）。"
        "旧引擎请升级，或先用 `tela quantize` 转成剪枝格式；"
        "如果已经在 0.5.21+，这个文件可能不是完整 checkpoint。",
        (
            "no tensor model.diffusion_model.adaln_t_table",
            "no tensor adaln_t_table",
        ),
    ),
    _rule(
        "JOB_WEIGHTS_CORRUPT",
        "模型权重损坏或格式不匹配",
        "重新下载该 .safetensors；如果是自己量化的产物，确认量化格式与架构匹配。",
        # Never match the bare word ``safetensors``: every "…not found: x.safetensors"
        # path ends with it, which turned every missing-file failure into a bogus
        # corruption report. Only match corruption-shaped phrases.
        (
            "invalid header",
            "safetensors: ",
            "safetensors error",
            "unexpected end of file",
            "checksum mismatch",
            "权重损坏",
        ),
    ),
    # Empty or whitespace-only ``--prompt @file``: tela 0.5.22 reports
    # "tela: --prompt is missing" followed by the usage block. A genuinely
    # missing file says "cannot read … (not a regular file)" instead, so this
    # literal is unambiguous. It has to stay ahead of JOB_BAD_ARGUMENT (usage
    # noise) and of any generic argument fallback; the ``--shots`` prompt
    # mappings live in ``diagnose()`` itself and never contain this literal.
    _rule(
        "JOB_PROMPT_MISSING",
        "提示词为空，引擎拒绝渲染",
        "在提示词卡里填写内容后重试；只含空格/换行的提示词同样算空。",
        ("--prompt is missing",),
    ),
    _rule(
        "JOB_BAD_ARGUMENT",
        "命令行参数被引擎拒绝",
        "用「命令预览」对照一次上游 flag；上游升级后部分参数名可能已变更。",
        ("unexpected argument", "unrecognized arguments", "unknown argument", "invalid value", "error: argument"),
    ),
)


def _tail(text: str) -> str:
    raw = str(text or "")
    if len(raw) <= DETAIL_LIMIT:
        return raw
    return raw[-DETAIL_LIMIT:]


def diagnose(
    exit_code: int | None,
    log_tail: str,
    engine_version: str | None = None,
    *,
    mode: str | None = None,
) -> dict[str, Any]:
    """Return ``{code, message, detail, hint}`` for one finished process.

    ``engine_version`` lets a rule distinguish failures whose cause is the engine
    build itself from failures caused by the user's files: tela 0.5.19 added an
    ``activeCodePage=UTF-8`` manifest that breaks its own ``nvidia-smi``
    preflight, which is a completely different bug from the output-directory
    enumeration trap of 0.5.18 (see ``app/nvsmi.py``).

    ``mode`` is the spec mode of the finished job. Storyboard renders pay for
    their shots through ``--shots``, and 0.5.18 has a second, unrelated 1113 up
    there that depends only on the *text* of a shot prompt: the same sentence
    passes through ``--prompt``. That case gets its own code so the user is not
    sent off to "clean up the output directory", which cannot help.

    Order of the 1113 family, and why:

    1. cancelled exit codes (someone stopped us — never a diagnosis at all);
    2. ``JOB_ENGINE_CODEPAGE`` (0.5.19's ``activeCodePage`` bug). It is a known
       upstream defect whose remedy is *roll back the engine*, so it keeps
       winning even for storyboards: relabelling it as a ``--shots`` prompt
       problem would point at wording instead of the version;
    3. ``JOB_SHOTS_PROMPT_CODEPAGE`` for ``mode == "storyboard"``;
    4. ``RULES``, where the generic 1113 -> ``JOB_PATH_UNENCODABLE`` lives.

    ``mode`` is keyword-only and defaults to ``None``, so every existing caller
    keeps the pre-storyboard behaviour byte for byte.
    """
    code_int = -1 if exit_code is None else int(exit_code)
    detail = _tail(log_tail)

    if code_int in CANCELLED_CODES:
        return {
            "code": "JOB_CANCELLED",
            "message": "任务已取消",
            "detail": detail,
            "hint": "",
        }

    lowered = str(log_tail or "").lower()
    if any(pattern in lowered for pattern in _UNICODE_PATTERNS):
        # 0.5.19's manifest bug is already documented with its own remedy
        # (roll back), so it stays ahead of the storyboard split: a storyboard
        # render on 0.5.19 is the engine bug, not the shot-prompt one.
        if _has_utf8_manifest(engine_version):
            return {
                "code": "JOB_ENGINE_CODEPAGE",
                "message": f"引擎 {engine_version} 在中文系统上存在编码缺陷",
                "detail": detail,
                "hint": (
                    "这是 tela 0.5.19 的已知上游缺陷（issue #260 / #284，PR #262 修复），"
                    "与你的模型、输出目录和参数无关：该版本让进程按 UTF-8 解码，"
                    "而 nvidia-smi 在中文系统上输出 GBK，启动时的显存预检因此崩溃。"
                    "在「设置 → 引擎」回滚到 0.5.18，或升级到 0.5.20 及以后。"
                    "本应用会自动为受影响的版本加一层 nvidia-smi 兼容层；"
                    "如果仍然出现，说明兼容层未能生效，请回滚引擎。"
                ),
            }
        # 0.5.18's second 1113, this one inside ``--shots``: which shot texts
        # blow up depends on the text itself, and ``--prompt`` with the same
        # sentence works fine. Nothing about the output directory is involved,
        # so it must not fall through to JOB_PATH_UNENCODABLE. 0.5.19 fixed the
        # UTF-8 handling (#212/#216), so newer engines must not be told to
        # reword their prompts.
        if mode == "storyboard" and version_key(engine_version or "") < _SHOTS_CODEPAGE_FIXED_IN:
            return {
                "code": "JOB_SHOTS_PROMPT_CODEPAGE",
                "message": "引擎在读取镜头的非 ASCII 提示词时发生编码错误",
                "detail": detail,
                "hint": (
                    "这是 tela 0.5.18 的 --shots 缺陷（0.5.19 起已修复，见 #212/#216）："
                    "同一段中文用 --prompt 传是正常的，但在镜头 JSON 里会因文本内容不同而"
                    "间歇性地报 Win32 1113。请升级引擎到 0.5.20 及以后；"
                    "或把这条故事板拆成单镜、在工作台（#/generate）逐镜渲染。"
                ),
            }

    for code, message, hint, patterns in RULES:
        if any(pattern in lowered for pattern in patterns):
            return {"code": code, "message": message, "detail": detail, "hint": hint}

    return {
        "code": "JOB_FAILED",
        "message": f"渲染失败（退出码 {code_int}）",
        "detail": detail,
        "hint": "展开原始日志查看最后几行；常见原因是显存、模型路径或参数不匹配。",
    }


# 0.5.19 is the first release that ships ``<activeCodePage>UTF-8</activeCodePage>``;
# #262 (0.5.20) keeps the manifest but re-encodes the ACP bytes inside the engine,
# so only 0.5.19 itself is broken.
_UTF8_MANIFEST_VERSIONS = {(0, 5, 19)}
# 0.5.19 fixed UTF-8 handling for prompt/shot files (#212/#216).
_SHOTS_CODEPAGE_FIXED_IN = (0, 5, 19)


def _has_utf8_manifest(engine_version: str | None) -> bool:
    if not engine_version:
        return False
    return version_key(str(engine_version)) in _UTF8_MANIFEST_VERSIONS


def engine_missing() -> dict[str, Any]:
    return {
        "code": "JOB_ENGINE_MISSING",
        "message": "没有可用的 tela 引擎",
        "detail": "",
        "hint": "在「设置 → 引擎」安装或链接一个可用版本后再运行。",
    }


def engine_unavailable(detail: str = "") -> dict[str, Any]:
    return {
        "code": "JOB_ENGINE_UNAVAILABLE",
        "message": "无法启动 tela 引擎",
        "detail": _tail(detail),
        "hint": "检查引擎文件是否完整，或在「设置 → 引擎」重新校验。",
    }
