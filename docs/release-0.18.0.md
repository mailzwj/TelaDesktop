# Tela Desktop 0.18.0 — Turing（`sm_75`）支持与自编译引擎引导

**发布日期**：2026-12-24

**安装包**：`TelaDesktop-Setup-0.18.0.exe`

## 亮点

- **支持 Turing（`sm_75`）显卡**：硬件白名单加入 `sm_75`，RTX 20 / GTX 16 /
  Quadro RTX / T4 不再在向导第一步被判为「硬件不支持」。
- **区分「引擎支持」与「发布包带内核」**：官方 tela 发布包只含 `sm_86 / 89 / 120`
  内核，所有 `sm_75` 卡都需要用 tela 源码按 `-DCMAKE_CUDA_ARCHITECTURES=75`
  自编译引擎，再通过「导入 zip」加载。
- **`sm_75` 不再一键安装官方包**：后端对 Release 安装返回
  `400 ENGINE_SM75_KERNEL_REQUIRED`，前端禁用「一键安装 / 更新」但保留「导入 zip」，
  避免下载一个必然报 `no kernel image` 的官方包。
- **更准确的失败诊断**：`no kernel image is available for execution on the device`
  现在走独立规则 `JOB_GPU_KERNEL_MISSING`；`tela doctor` 的
  `kernel_image_ok` / `cuda_architectures` 映射为 `kernelImageOk` /
  `cudaArchitectures`，缺内核时 issues 为 `GPU_KERNEL_MISSING`。
- **补齐 `sm_75` 的校验**：`w4a4` 与 `vae-video-dec=int4` 在 `sm_75` 上被
  `V15_TURING_QUANT` 拦截；`sm_75` 搭配 tela `< 0.5.20` 时报
  `V01_GPU_ENGINE_VERSION`。
- **自我纠正的提示文案**：`sm_75` 不再按型号名判断，GTX 16 / Quadro RTX / T4
  与 RTX 20 一样收到自编译提示；8 GB 以上的 `sm_75` 也标为 `warn`。

## 实现说明

- `app/hardware.py`：`_SUPPORTED_CC` 包含 `7.5: "sm_75"`；`GpuInfo.needs_sm75_kernel`
  只按算力判断，不再用 `RTX 20x0` 型号名正则（RTX 2050 笔记本实际是 `sm_86`）。
- `app/server.py`：`/api/engine/install` 的 `{version}` 路径在 `sm_75` 上拒绝，
  `{zipPath}` 路径放行。
- `app/validate.py`：`V01_GPU_ENGINE_VERSION`、`V15_TURING_QUANT`。
- `app/diagnose.py`：`JOB_GPU_KERNEL_MISSING`。
- `app/engine.py`：doctor 映射 `kernelImageOk` / `cudaArchitectures` 与
  `GPU_KERNEL_MISSING`。
- 前端：`web/src/lib/gpu.ts::needsSm75Kernel`；`Onboarding.tsx`、`Overview.tsx`、
  `EngineSettings.tsx` 共用同一判定。

## 验证

- 后端 `pytest`：**1446 passed**。
- 前端 `tsc --noEmit`：0 error。
- `pnpm build` 通过（1799 modules，bundle 947.49 kB / CSS 126.98 kB）。
- `build.ps1 -Version 0.18.0` 完整流水线通过：前端、PyInstaller、冒烟、NSIS 均成功。
- 冒烟 `/api/health` 返回 `version 0.18.0`（RTX 5090 / 驱动 621.47、引擎 installable）。
- 前端生产构建产物：`index-BRjIyxtT.js` 947,494 B / `index-lD8ny4pL.css` 126,975 B。
- **尚未执行**：在真实 `sm_75` 机器上用自编译引擎跑完整出片；本机只有 RTX 5090。

## 产物

| 产物 | 大小 | SHA256 |
| --- | --- | --- |
| `dist\TelaDesktop-Setup-0.18.0.exe` | 23,110,776 B | `B6A81C67BF57C8690A633B08F397CDE380AFE9B1D0E0268C630DC1841FC01F5D` |

安装包同时同步到 `F:\TelaStudio-发布\TelaDesktop-Setup-0.18.0.exe`（SHA256 相同）。
安装包未内置 tela 引擎与任何模型。
