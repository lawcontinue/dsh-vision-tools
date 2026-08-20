# dsh-vision-tools

**DeepSeek Harness（DSH / dsh）视觉插件** · 给纯文本模型的 agent 补上「眼睛」：读 PDF、看图、精确 OCR。

> ⚠️ **非官方社区项目（Unofficial community project）**：与 DeepSeek AI 无隶属关系，仅为开源 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 的第三方扩展。请勿向官方仓库反馈本插件的问题。

## 这是什么

DSH 驱动的模型通常是纯文本的（DeepSeek / Qwen / Llama 等），无法读图和 PDF。本插件注册三个模型可调用的工具，通过外挂视觉模型把「像素」变成「文字」，文本模型不需要更换：

| 工具 | 用途 | 实现路径 |
|---|---|---|
| `read_pdf` | 抽取 PDF 文字层；**扫描件自动渲染成 PNG** 并返回路径 | 本地 PyMuPDF，零视觉成本 |
| `analyze_image` | 图片理解 / 内容描述 | 云端视觉模型（默认智谱 GLM-4.6V，走 Z.ai Coding Plan） |
| `ocr_image` | 逐字精确 OCR（小字、表格、票据、代码截图） | 同上 + OCR 专用提示词 + 更大 token 上限 |

```
read_pdf      PDF ──► PyMuPDF 抽文字层（无文字层则渲成 PNG 返回路径）
analyze_image 图 ──► ctx.fs 沙箱读字节 ──► stdin(base64) ──► python helper ──► 视觉 API ──► 文字描述
ocr_image     图 ──► 同上，OCR 提示词 + ocrMaxTokens
```

## 安全设计

- **沙箱内读文件**：所有文件经 DSH 的 `ctx.fs.readBytes()` 读取（与内置 `read` 工具同一沙箱/审批边界）；Python 帮手**从不打开**模型给的路径。
- **无命令行注入面**：文件路径与 prompt 全部经 stdin JSON 传递，命令行只含常量。
- **API key 不落盘、不上命令行**：key 解析顺序为 `vision_config.json` → 环境变量 `VISION_API_KEY` / `ZHIPU_API_KEY` / `ZAI_CODING_CN_API_KEY` → `~/.dsh/.credentials.yaml`（DSH 凭据文件，自动复用已有 key）。
- **图片只发往你自己配置的 `apiBase`**，无任何遥测。

## 环境要求

- [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)（`dsh`）
- Python 3.8+（在 PATH 上），并安装 PyMuPDF：`pip install pymupdf`
- 一个 OpenAI 兼容的视觉模型端点（默认配置为智谱 Z.ai Coding Plan 的 `glm-4.6v`；任何 `/chat/completions` 兼容端点均可）

## 安装

**1. 把本目录放到一个稳定路径**（任意位置均可，插件自定位），例如：

```
E:\tools\dsh-vision-tools\
├── plugin.mjs
├── vision_helper.py
├── vision_config.json      # 从 vision_config.example.json 复制并填写
└── ...
```

**2. 配置 `vision_config.json`**（复制 `vision_config.example.json`）：

```json
{
  "apiBase": "https://api.z.ai/api/coding/paas/v4",
  "apiKey": "",
  "model": "glm-4.6v",
  "ocrModel": "glm-4.6v",
  "ocrMaxTokens": 4096,
  "timeoutSec": 90,
  "maxTokens": 1024,
  "temperature": 0.2
}
```

| 字段 | 说明 |
|---|---|
| `apiBase` | 任意 OpenAI 兼容端点（自动补 `/chat/completions`）。示例：Z.ai `https://api.z.ai/api/coding/paas/v4`；智谱开放平台 `https://open.bigmodel.cn/api/paas/v4`；阿里 DashScope `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| `apiKey` | 留空则走环境变量 / `~/.dsh/.credentials.yaml` 回退（推荐） |
| `model` | `analyze_image` 使用的视觉模型 |
| `ocrModel` | `ocr_image` 使用的模型（如需专用 OCR 模型可改，注意其输出格式需为纯文本） |
| `ocrMaxTokens` | OCR 模式的 token 上限（防止整页密集文字被截断） |

**3. 注册到你的 agent preset**：复制 `standard` 预设后在 `agent.cordis.yml` 末尾追加一行（`name` 用插件的**绝对路径**，preset loader 会自动转 `file:` URL）：

```yaml
# ── vision ──────────────────────────────────────────────────────────────
# read_pdf / analyze_image / ocr_image: 消费宿主 tools/fs/shell，不发布服务，
# 无需 isolate realm。插件自包含（仅 node: 内建依赖），绝对路径引用即可。
- id: vision-tools
  name: E:/tools/dsh-vision-tools/plugin.mjs
```

**4. 重启 DSH**，在装了该预设的会话里即出现三个工具。对 agent 说「读一下 xxx.pdf」「看看 xxx.png」「OCR 这张发票」即可。

## 使用示例

```
用户：读一下 report.pdf 第 3-5 页
     → read_pdf(path="report.pdf", pages="3-5")

用户：这张截图里报错写了什么？
     → ocr_image(path="error.png")

用户：这张照片里有什么？
     → analyze_image(path="photo.jpg", prompt="描述图片内容")
```

## 已知限制

- `ocrModel` 若切换到返回 JSON 格式的专用 OCR 模型（如 `glm-ocr`），需自行适配输出解析。
- 扫描 PDF 自动渲染上限 10 页（150 DPI）；`_render/` 目录不自动清理。
- 图片 ≤ 20MB、PDF ≤ 50MB，超限干净报错。
- 视觉描述有损：云端视觉模型的 OCR 精度即本工具上限；关键数据请复核。

## 致谢

- [DeepSeek](https://github.com/deepseek-ai) — DeepSeek Harness
- [智谱 / Z.ai](https://open.bigmodel.cn) — GLM-4.6V 视觉模型
- [PyMuPDF](https://pymupdf.readthedocs.io) — PDF 解析

## License

MIT
