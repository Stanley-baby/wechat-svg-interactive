<p align="center">
  <img src="./assets/readme/hero.svg" width="100%" alt="wechat-svg-interactive v0.6.0: zero-cost WeChat Official Account SVG/HTML interactive workbench with iSVG reference alignment, whitelist validation, infinite live canvas, real-device focus presets, LAN QR preview, synced compare mode, patch branching, and draft pin batching">
</p>

<p align="center">
  <code>v0.6.0</code> · <code>MIT License</code> · <code>Zero JS</code> · <code>Zero Paid Editor</code> · <code>WeChat Safe</code> · <code>Python Stdlib Only</code>
</p>

面向 **微信公众号推文** 的零成本 SVG / HTML 交互排版 Agent Skill。先用高定品牌案例（iSVG 灵感库）对齐视觉与交互预期，产出 **100% 符合微信白名单** 的互动模块与多屏长卷，再通过内置 **无限自由画布工作台** 完成 `375px` 预览、双击改字换图、局部 Patch 分支合并、草稿批量批注与一键 AI 唤醒。

---

## v0.6.0 自由画布工作台

<p align="center">
  <img src="./assets/readme/canvas.svg" width="100%" alt="Live Canvas v0.6.0 architecture: patch card branching with four-way lineage edges, SHA conflict check, and .bak splicing on the left; draft-and-batch pin comments with agentapi direct wake or --wait-comment fallback on the right; outline peek, minimap sync, compare mode, real-device focus presets, fold guides, and on-demand LAN QR preview along the bottom">
</p>

- **无限画布 + 零刷新热协作**：支持平滑平移/缩放（`Shift+0` 回到 `100%`、`Shift+1` 适应全部、`Shift+2` 定位选中；视口使用 `overflow: clip` 杜绝滚动裁切）、多画板自由拖排、目录热发现与 `.bak` 备份回写；`320 / 375 / 390 / 430 / 677px` 宽度切换（切宽保持当前缩放不误跳全图）、深色模式对比度预览与 SMIL 时间轴拖拽一应俱全。
- **逐张看真机整屏框 + 参考线与占比**：内置 6 档机型预设（`SE1 320×568`、`SE2/3 375×667`、`X/mini 375×812`、`12/13/14 390×844`、`Pro Max 430×932`、`PC 677`），模拟固定上下栏并随滚动收起标题栏（标注参考估算值）；支持独立开关 `上下栏`、`留白 16px / 通栏 0px`、`适屏` 与 `一屏参考线 (G)`（悬停顶层模块实时显示像素高与一屏占比，超 `100%` 提示）。`.phone` 边框改为 `box-shadow` 不占布局宽度，`375px` 下正文精确净宽 `343px`。
- **按需局域网 QR 扫码真机实测**：点击「真机实测」按需启动独立的只读临时局域网服务（绑定 `0.0.0.0:0` 与随机 token，写接口始终仅限 `127.0.0.1`），纯 Python 标准库生成 QR Code SVG；手机扫码打开后实时回传 `window.innerWidth × innerHeight`、`safe-area-inset-top/bottom`、`devicePixelRatio` 与 `MicroMessenger` 标识，停止共享或闲置超时自动关闭。
- **左大纲、小地图与四向血缘连线**：左侧画板大纲支持收起后边缘悬停弹出；右下角小地图实时同步选中框并支持单击直跳对应画板；血缘连线按相对位置四向自动切口（可跨卡拱顶避让），配固定尺寸开放箭羽与底层 Halo，深浅色均清晰。
- **同步对比模式（`M`）**：在大纲勾选 2 张以上方案（点 `比`）或从卡片 `⋯` 菜单加入对比，即可在视口内同步播放 SMIL 动画、共享时间轴拖拽、在浏览模式下镜像 `begin="click"` 点击交互，并支持一键 `居中` 与 `重播` 重置初始态。
- **低开销渲染与精修 HUD**：移除高耗 `backdrop-filter` 改用随深浅色切换的实色微透 HUD，默认按需播放 SMIL（仅选中/悬停/对比且在视口内的画板播放），配合 `/api/state?since=<ver>` 增量轮询大幅降低闲置 CPU 与轮询体积；卡片顶部为单行悬停工具栏与内嵌血缘选择器，搭配全局自定义 tooltip。
- **局部 Patch 分支与安全合并**：对单个 `<svg>`/`<section>` 衍生对比时，只生成轻量的 `<!-- wxsvg-patch -->` 片段卡片（附虚线血缘连线）；点击「套用到原稿」可零写盘临时预览整体配色，点击「采纳并合并」自动校验 `targetSha`、备份 `.bak`、字节级替换并归档同组废案至 `.wxsvg_trash/`（支持恢复与彻底清理）。
- **草稿批量批注 + 双通道 AI 唤醒**：钉批注默认暂存为 **`待发`（琥珀色图钉）**，可攒齐多条后点抽屉 **`发给 AI (N)`** 打包成一条唤醒消息，也支持勾选 `立即发给 AI` 直推；发送期间按钮锁定为 `发送中…` 防止重复推送。
  - **Antigravity 环境**：自动探测 `ANTIGRAVITY_CONVERSATION_ID` 与 `agentapi`（兼容 `language_server agentapi` 子命令），零轮询直推当前会话。
  - **Codex / Claude Code / 其他 Agent**：自动回退 `file` 模式，使用 `--wait-comment`（忽略未发草稿）、`--read-feedback` 与 `--resolve` 完整闭环。

---

## 五步闭环工作流

<p align="center">
  <img src="./assets/readme/workflow.svg" width="100%" alt="Five-stage closed-loop pipeline: diagnose and align with iSVG cases, compile whitelist-safe recipes or timeline.json, validate against WeChat sanitizer rules, edit on the free live canvas, and push batched comments or merge patch branches">
</p>

1. **诊断 + iSVG 参考对齐**：动态判断**加在哪、加几个、为什么加**，不硬性限制模块数量；先输出「位置 · 模块 · 真实参考 · 借鉴点 · 零成本还原度」对齐表。内置底库不够贴合时，会明确询问是否前往 `isvg.com` 实时扩搜。
2. **白名单配方与时间轴编译**：常规局部模块直接复用无 `id` 嵌套冒泡与 CSS 零高度滚动容器；多屏自动播放长卷用 `timeline.json` 写秒数时码，编译出精确归一化 `keyTimes`。
3. **微信合规体检**：运行 `validate_wechat_svg.py` 逐标签拦截禁用语法（`id`、`<style>`、`<clipPath>`、`<mask>`、`<filter>`、`fill-opacity` 动画、`<mpvoice>` 等），直到 `0 errors` 才放行。
4. **自由画布改稿与合规预览**：离线模式生成单文件 HTML，双击即用；加 `--serve --open` 开启本地热重载工作台，支持双击改字、拖图预览、顶层 `<section>` 排序与干净富文本复制。
5. **批量批注与 Patch 合并**：攒好批注一次发给 AI，对局部改动直接用 Patch 卡片对比并字节级合并，终稿一键复制粘贴到公众号草稿箱。

---

## 六大零成本交互配方

<p align="center">
  <img src="./assets/readme/recipes.svg" width="100%" alt="Six zero-cost WeChat interaction families: nested bubbling click-expand, pathLength exploded callout, horizontal swipe gallery, zero-height dual-layer parallax, seamless SVG marquee, and timeline-compiled zine">
</p>

| 交互家族 | iSVG 高定品牌参考 | 零成本实现方式 | 适用场景 |
| :--- | :--- | :--- | :--- |
| **点击展开 / 冒泡** | HEYTEA 喜茶 · GQStudio · 华为终端 | 无 `id` 多层 `<g>` 嵌套冒泡 + 深层透明热区 | 封面轻展开、折叠参数表、分层揭晓 |
| **产品拆解 / 生长连线** | JZCreative《时间的结构》· NIKE · Another Man | `pathLength="100"` 配合 `stroke-dashoffset` | 硬件/包袋/服饰结构标注、卖点指认 |
| **跟手横滑画廊** | 路易威登 LV · 杰克丹尼威士忌 | `overflow-x: auto` + 弹性多图卡片露边引导 | 多配色对比、多角度实拍、Before/After |
| **零高度双层视差** | Apple · Tiffany 蒂芙尼 · LVMH · 奥迪 | `height: 0; overflow: visible` 底图静止 + 前景横滑 | 品牌宣言、人物专访、Lookbook 景深 |
| **一条线与跑马灯** | 香奈儿 Chanel《一根线的旅程》· HEYTEA 喜茶 | SVG `animateTransform` 双份无缝平移 | 品牌金句流、Logo 墙、极简线条叙事 |
| **独立短循环 / 长卷** | 星巴克中国 · 霸王茶姬 CHAGEE · 赛博禅心 | `timeline.json` 编译长卷 / 局部 **4–7s** 短循环 | 新品发布会大片、长文动态小图示 |

> 完整案例链接与零成本还原度评估见 [`references/isvg-case-index.md`](references/isvg-case-index.md)。

---

## 快速安装与使用

### 1. 安装 Skill

```bash
# 通过 Skills CLI 安装到你的 Agent 环境
npx skills add Stanley-baby/wechat-svg-interactive

# 或直接克隆到本地技能目录
git clone https://github.com/Stanley-baby/wechat-svg-interactive.git ~/.gemini/config/skills/wechat-svg-interactive
```

### 2. 对话触发示例

```text
# 场景 A：整篇诊断 + iSVG 参考对齐（推荐）
帮我看看这篇公众号产品稿，哪里适合加 SVG 互动动画、加几个、为什么，先找几个高端品牌 iSVG 案例跟我对齐再写代码。

# 场景 B：直做单模块 + 拉起自由画布协作
直接用无 ID 冒泡和 pathLength 连线做一个「点击产品图展开内部细节」的 SVG 模块，过完微信白名单体检后用 --serve 拉起自由画布。

# 场景 C：制作多屏自动播放 SVG 长卷
帮我按这份分镜写一个 6 屏自动播放的公众号 SVG 长卷（timeline.json + skeleton.svg），编译并校验到 0 errors。
```

### 3. 随附 CLI 脚本（纯 Python 标准库，零外部依赖）

```bash
# 1) 检索 iSVG 高定案例（加 --live 可实时扩搜 isvg.com）
python3 scripts/search_isvg.py -q "喜茶 滚动"
python3 scripts/search_isvg.py -c explode --live --pages 3 -n 5

# 2) 编译 timeline.json 时间轴到骨架 SVG
python3 scripts/timeline_compile.py timeline.json skeleton.svg -o compiled.svg

# 3) 微信白名单与体积合规体检（必须 0 errors）
python3 scripts/validate_wechat_svg.py compiled.svg

# 4) 生成离线单文件自由画布
python3 scripts/build_preview.py variant-a.html variant-b.html -o canvas.html --title "预览标题"

# 5) 开启本地热重载协作工作台（支持 --watch-dir 自动发现新稿 / Patch）
python3 scripts/build_preview.py variant-a.html variant-b.html \
  -o canvas.html --labels "方案A,方案B" --serve --port 4318 --open

# 6) 非 Antigravity Agent 回退通道：等待批注与回执
python3 scripts/build_preview.py --wait-comment --comments-file .wxsvg_comments.json
python3 scripts/build_preview.py --resolve <comment_id> --reply "已修改并通过校验" --comments-file .wxsvg_comments.json
```

---

## 目录结构与边界

```text
wechat-svg-interactive/
├── SKILL.md                        # Skill 路由入口与核心执行协议
├── manifest.json                   # 元数据与平台适配声明 (v0.6.0)
├── assets/readme/                  # Soft-Tech 纯矢量 README 视觉系统
│   ├── hero.svg                    # 主视觉 + 画布/Patch/批注微缩实景
│   ├── canvas.svg                  # 自由画布 Patch 合并与双通道唤醒架构
│   ├── workflow.svg                # 五步闭环工作流
│   └── recipes.svg                 # 六大零成本交互配方
├── references/
│   ├── wechat-whitelist.md         # 微信正文放行 / 拦截清单与数值红线
│   ├── interaction-recipes.md      # 冒泡、pathLength、横滑、视差、跑马灯配方
│   ├── timeline-dsl.md             # timeline.json 时码 DSL 规范
│   ├── isvg-case-index.md          # 27+ 已核验高端品牌 iSVG 案例索引
│   └── live-canvas.md              # 自由画布、Patch 合并与批注唤醒协议
├── scripts/
│   ├── search_isvg.py              # 本地索引 + isvg.com 实时检索工具
│   ├── timeline_compile.py         # 时码 → SMIL keyTimes 编译器
│   ├── validate_wechat_svg.py      # 微信白名单 / 禁区 / 体积校验器
│   └── build_preview.py            # 离线画布 + 本地热协作服务器
└── evals/                          # 中英文触发路由评测集
```

**边界与发布前提醒**：
- **不处理**：从零代写整篇推文、无互动纯静态 Markdown 排版、JS/Canvas 小程序游戏、付费编辑器专有加密格式。
- **发布前必测**：本地拖入预览的 `data:` 图片与外链图需先上传公众号素材库并替换为 `mmbiz.qpic.cn` 链接；桌面端微信对部分 SMIL 点击支持不完整，粘贴到草稿箱后务必发至 **iOS 与 Android 真机微信** 实测，并复核深色模式对比度。

---

## 致谢与协议

本 Skill 的工程规则与思路受益于开源社区前辈实践：[JamieJustTang/wechat-animating](https://github.com/JamieJustTang/wechat-animating)、[Jane-xiaoer/xiaoer-wx-svg](https://github.com/Jane-xiaoer/xiaoer-wx-svg)、[JZCreative/svg-bubbling-strategy-SVG](https://github.com/JZCreative/svg-bubbling-strategy-SVG) 以及 [iSVG 灵感库](https://www.isvg.com/)。

采用 [MIT License](LICENSE) 开源。
