# Tela Desktop 0.18.2 — 使用教程（视频教程二维码）+ MV 分镜任务保活

**发布日期**：2026-12-26

**安装包**：`TelaDesktop-Setup-0.18.2.exe`

## 亮点

- **MV 分镜生成中切换页面不再丢失任务**（同版本重打包）：分镜生成进行中切到其他页面、
  再切回「MV 制作」，仍能看到进行中的「生成分镜」状态与「取消生成」；完成后直接进入
  分镜预览。输入、草稿与提示词校验也一起保留，返回最近项目时提供「继续编辑」入口。
  实现在新增的全局 store（`web/src/stores/mv.ts`），请求在页面卸载后继续完成并写回状态。
- **使用教程入口**：左侧栏「设置」下方新增「使用教程」（`#/tutorials`，不占设置页签）。
- **清单驱动**：页面从 `resources/tutorials/manifest.json` 读取 8 集视频教程，按清单顺序展示
  第几集、标题与二维码；标题与抖音链接全部来自该 JSON，前端没有写死任何一集。新增教程只需
  往清单加条目并放入对应 PNG。
- **扫码观看**：点击二维码图片或「二维码」按钮打开放大弹窗，白底大图方便用手机抖音扫码；
  弹窗内也能「在浏览器中打开」。二维码始终白底黑码，三套主题下都不反色。
- **外部浏览器打开**：每张卡片的「打开视频」把 `url`（抖音短链）交给系统默认浏览器；只接受
  `http(s)` 链接，失败时用 toast 提示。
- **内置资源与鉴权**：二维码通过 `GET /api/tutorials/{id}/qr` 提供（`image/png`，
  `Cache-Control: private, max-age=3600`），源文件在 `resources/tutorials/` 并随安装包分发，
  不在 `web/dist` 里；清单或图片损坏时页面显示错误与「重试」。
- **可记忆路由**：`#/tutorials` 已加入可记住页面的路由列表；`Ctrl+1…8` 的编号保持不变。
- **标题固定两行**：教程卡片标题占位固定为两行（超出截断并 `title` 悬停显示完整标题），
  同一行多张卡片的「打开视频 / 二维码」按钮底部对齐。

## 验证

- 后端 `pytest`：**1489 passed**（新增 `tests/test_tutorials.py` 10 条）。
- 前端 `tsc --noEmit`：0 error。
- `pnpm build` 通过（1806 modules；`index-BuGjjAe7.js` 983,616 B / `index-CcrQLQF6.css` 136,440 B）。
- `build.ps1 -Version 0.18.2` 完整流水线通过：前端、PyInstaller、冒烟、NSIS 均成功。
- 冒烟 `/api/health` 返回 `version 0.18.2`。
- 真实启动冒烟：`GET /api/tutorials` 按顺序返回 8 集；`GET /api/tutorials/t01/qr` 返回
  `200 image/png`（141,076 B，`private, max-age=3600`）。
- **尚未执行**：真实 GUI 点击走查（扫码放大弹窗、外部浏览器打开抖音链接）；MV 分镜
  「生成中切换页面再回来」也只做了类型检查与构建验证，未做带真实视觉模型的端到端走查。

## 产物

| 产物 | 大小 | SHA256 |
| --- | --- | --- |
| `dist\TelaDesktop-Setup-0.18.2.exe` | 24,129,127 B | `5DCA00BCCFF0054A945C17CECBB2CCC8723AB929CDEB287EC205FDAB51DA8D8F` |

安装包同时同步到 `F:\TelaStudio-发布\TelaDesktop-Setup-0.18.2.exe`（SHA256 相同）。
安装包未内置 tela 引擎与任何模型。
