<p align="center">
  <img src="./assets/readme/hero.svg" width="100%" alt="wechat-svg-interactive: zero-cost WeChat Official Account SVG/HTML interactive module and timeline zine skill with iSVG reference alignment and 375px mobile preview">
</p>

<p align="center">
  <code>v0.2.0</code> · <code>MIT License</code> · <code>Zero JS</code> · <code>Zero Paid Editor</code> · <code>WeChat Sanitizer Safe</code>
</p>

面向 **微信公众号推文** 的零成本 SVG / HTML 交互排版 Agent Skill。先用高定品牌案例（iSVG 灵感库）与你对齐视觉与交互预期，再产出 **100% 符合微信白名单** 的互动模块与多屏长卷，附带本地合规体检与 `375px` 手机预览页（支持深色模式与一键复制富文本）。

---

## 为什么做它

- **零付费编辑器成本**：用纯原生 SMIL、无 `id` 嵌套冒泡与 HTML/CSS 零高度滚动容器，覆盖日常 90% 的商业编辑器高频交互，无需购买付费排版会员。
- **不硬性限制模块数量**：不套死“每篇只加 1～2 个”模板，而是根据你的文章结构、阅读节奏与图片素材，动态判断**加在哪、加几个、为什么加**。
- **写代码前先对齐标杆案例**：内置 27+ 已核验链接的 iSVG 高定品牌案例（喜茶、Apple、LV、Chanel、Tiffany、NIKE、华为等）；底库不够贴合时，先询问是否实时扩搜，再动手写代码。
- **发稿前机器先拦一遍雷**：自动拦截会被微信草稿箱静默删掉或拒收的标签与属性（`id`、`<style>`、`<clipPath>`、`<mask>`、`fill-opacity` 动画、`<mpvoice>` 等），减少真机返工。

---

## 四步闭环工作流

<p align="center">
  <img src="./assets/readme/workflow.svg" width="100%" alt="Four-stage closed-loop workflow: diagnose and align with iSVG cases, compile whitelist-safe recipes or timeline.json, validate against WeChat sanitizer rules, and export 375px mobile preview">
</p>

1. **诊断 + iSVG 参考对齐**：读取文章或产品资料，输出「位置 · 模块 · iSVG 真实参考 · 借鉴点 · 0 成本还原度」对齐表；若内置底库不够贴合，会明确提示并询问是否前往 `isvg.com` 实时扩搜。
2. **白名单配方与时间轴编译**：常规局部模块直接套用白名单配方；多屏自动播放长卷使用 `timeline.json` 写秒数时码，由脚本编译出精确的归一化 `keyTimes`。
3. **微信合规体检**：运行 `validate_wechat_svg.py` 逐标签检查，直到 `0 errors` 才放行，并对非微信图床链接（需上传换 `mmbiz.qpic.cn`）给出明确提醒。
4. **375px 手机预览与粘稿**：生成独立 `preview.html`，支持重播动画、切换微信深色模式，点击「复制为富文本」即可直接 `Cmd+V` 粘贴到公众号后台草稿箱。

---

## 零成本交互能力 & iSVG 高定参考

<p align="center">
  <img src="./assets/readme/recipes.svg" width="100%" alt="Six zero-cost WeChat interaction families: click-expand bubbling, exploded callout, horizontal swipe gallery, zero-height dual-layer parallax, seamless SVG marquee, and timeline-compiled zine">
</p>

| 交互家族 | iSVG 真实高定参考 | 零成本实现方式 | 适用场景 |
| :--- | :--- | :--- | :--- |
| **点击展开 / 冒泡** | HEYTEA 喜茶 · GQStudio · 华为终端 | 无 `id` 多层 `<g>` 嵌套冒泡 + 深层透明热区 | 封面轻展开、折叠参数表、分层揭晓文案 |
| **产品拆解 / 生长连线** | JZCreative《时间的结构》· NIKE · Another Man | `pathLength="100"` 配合 `stroke-dashoffset` + 错峰弹出 | 硬件/包袋/服饰结构标注、卖点指认 |
| **跟手横滑画廊** | 路易威登 LV · 杰克丹尼威士忌 | `overflow-x: auto` + 弹性多图卡片（`N × 86%` 露边引导） | 多配色对比、多角度实拍、Before/After |
| **零高度双层视差** | Apple · Tiffany 蒂芙尼 · LVMH · 奥迪 | `height: 0; overflow: visible` 静态底图 + 前景横滑 | 品牌宣言、人物专访、Lookbook 沉浸景深 |
| **一条线与跑马灯** | 香奈儿 Chanel《一根线的旅程》· HEYTEA 喜茶 | SVG `animateTransform` 双份无缝平移 / `draw` 路径 | 品牌金句歌词流、Logo 墙、极简线条叙事 |
| **独立短循环 / 长卷** | 星巴克中国 · 霸王茶姬 CHAGEE · 赛博禅心 | `timeline.json` 编译长卷 / 文中局部 **4～7s** 独立短循环 | 新品发布会大片、长文穿插动态小图示 |

> 完整案例链接与还原度评估表见 [`references/isvg-case-index.md`](references/isvg-case-index.md)。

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
# 场景 A：给整篇文章做诊断 + iSVG 参考对齐（推荐）
帮我看看这篇公众号产品稿，哪里适合加 SVG 互动动画、加几个、为什么，先找几个高端品牌 iSVG 案例跟我对齐再写代码。

# 场景 B：跳过参考对齐，直接做一个具体模块
直接用无 ID 冒泡和 pathLength 连线，给我的公众号推文做一个「点击产品图展开内部细节」的 SVG 模块，并出 375px 预览。

# 场景 C：制作多屏自动播放 SVG 长卷
帮我按这份分镜写一个 6 屏自动播放的微信公众号 SVG 长卷（timeline.json + skeleton.svg），编译后过一遍微信白名单体检。
```

### 3. 随附 CLI 脚本（纯 Python 标准库，零外部依赖）

```bash
# 1) 检索 iSVG 高定案例（加 --live 可实时抓取 isvg.com 最新列表）
python3 scripts/search_isvg.py -q "喜茶 滚动"
python3 scripts/search_isvg.py -c explode --live --pages 3 -n 5

# 2) 编译 timeline.json 时间轴到骨架 SVG
python3 scripts/timeline_compile.py timeline.json skeleton.svg -o compiled.svg

# 3) 微信白名单与体积合规体检（必须 0 errors）
python3 scripts/validate_wechat_svg.py compiled.svg

# 4) 生成 375px 手机预览页（含深色模式切换 & 一键复制富文本）
python3 scripts/build_preview.py compiled.svg -o preview.html --title "预览标题"
```

---

## 目录结构与边界

```text
wechat-svg-interactive/
├── SKILL.md                        # Skill 路由入口与核心执行协议
├── manifest.json                   # 生命周期与平台适配声明
├── assets/readme/                  # README 纯矢量视觉资产
├── references/
│   ├── wechat-whitelist.md         # 微信正文放行 / 拦截清单与数值红线
│   ├── interaction-recipes.md      # 冒泡、pathLength、横滑、视差、跑马灯配方
│   ├── timeline-dsl.md             # timeline.json 时码 DSL 规范
│   └── isvg-case-index.md          # 27+ 已核验高端品牌 iSVG 案例索引
├── scripts/
│   ├── search_isvg.py              # 本地索引 + isvg.com 实时检索工具
│   ├── timeline_compile.py         # 时码 → SMIL keyTimes 编译器
│   ├── validate_wechat_svg.py      # 微信白名单 / 禁区 / 体积校验器
│   └── build_preview.py            # 375px 预览与富文本复制页生成器
└── evals/                          # 中英文触发路由评测集
```

**边界与发布前提醒**：
- **不处理**：从零代写整篇推文、无互动纯静态 Markdown 排版、JS/Canvas 小程序游戏、付费编辑器专有加密格式。
- **发布前必测**：非微信图床的图片需先上传公众号素材库并替换为 `mmbiz.qpic.cn` 链接；由于桌面端微信对部分 SMIL 点击支持不完整，粘贴到草稿箱后务必发至 **iOS 与 Android 真机微信** 实测，并顺手核对一次深色模式对比度。

---

## 致谢与协议

本 Skill 的工程规则与思路受益于开源社区前辈实践：[JamieJustTang/wechat-animating](https://github.com/JamieJustTang/wechat-animating)、[Jane-xiaoer/xiaoer-wx-svg](https://github.com/Jane-xiaoer/xiaoer-wx-svg)、[JZCreative/svg-bubbling-strategy-SVG](https://github.com/JZCreative/svg-bubbling-strategy-SVG) 以及 [iSVG 灵感库](https://www.isvg.com/)。

采用 [MIT License](LICENSE) 开源。
