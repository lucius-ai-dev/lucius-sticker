# lucius-sticker

作者：卢修斯 Lucius

用自己的角色制作微信静态表情或循环 GIF。助手负责整理创意、文案与制作步骤，Python 在本地切图、加字、合成动画、检查并打包。角色原画和复杂动作的连续关键帧需要由你或生图工具提供。

第一次制作表情？可以先看「[微信表情制作指南（飞书）](https://rcn2g3b8ajfq.feishu.cn/wiki/LcKMwPJvHiDPuak8FcRcMRs7nme)」，阅读简明教程、下载工具包，用自己的角色图做一张「收到」。

## 安装与准备

准备 Python 3.9 或更新版本，以及有权用于作品的中文字体。保留完整的 `lucius-sticker` 文件夹，在其中打开终端。

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

**Windows PowerShell**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

如使用 Codex CLI 或 IDE 扩展，可先将完整文件夹放入用户目录的 `.agents/skills/lucius-sticker/`，再进入该文件夹，按上述步骤创建虚拟环境并安装依赖。打开会话，附上角色图，告诉助手使用此 Skill 目录中的虚拟环境。如果技能列表中没有出现 `lucius-sticker`，请重启 Codex。例如：

> 用 $lucius-sticker 把我的角色做成「收到」「等等」「加油」。先给我看三张小图，我确认动作和文字后再继续。

本轮实测环境为 macOS 26.5.2（Apple Silicon）、Python 3.9.6、Pillow 11.3.0、NumPy 2.0.2。自检使用系统中文字体。脚本会查找苹方、黑体、微软雅黑或 Noto CJK 等字体；若找不到，可在处理和合成命令后加 `--font "字体文件路径"`。自检命令使用内置的字体查找位置，详见 [字体说明](references/generation.md#字体)。Windows、Linux 尚未验证。

## 一分钟试做

激活环境后运行以下命令，输出到新的演示目录：

```bash
python scripts/image.py self-test --output-dir ../sticker-demo
```

脚本自带测试角色，生成六张 240×240 透明 PNG。打开 `../sticker-demo/build/preview.png` 查看整组，打开 `../sticker-demo/chat-preview.png` 查看 96px 聊天效果。每次自检会写入相同文件名，请使用单独目录。

## 换成自己的素材

在 Skill 目录旁建立 `my-stickers`，把自己的素材放进去。根据手头素材选择一条命令。

```bash
# 单张无字角色图：去背景、适配尺寸、加字
python scripts/image.py prepare ../my-stickers/input.png ../my-stickers/收到.png --caption "收到"

# 两行三列宫格：沿格间留白切分；可用 --captions-json 指定按格排列的文案数组
python scripts/image.py split-sheet ../my-stickers/sheet.png ../my-stickers/split --rows 2 --cols 3

# 单张图做轻动效；还可选择 sway 或 pulse
python scripts/animation.py light ../my-stickers/input.png ../my-stickers/加油.gif --motion bounce --caption "加油"

# 挥手、遮眼等动作：按 JSON 中的帧顺序和停留时间合成
python scripts/animation.py keyframes ../my-stickers/frames.json ../my-stickers/挥手.gif
```

关键帧至少两张，需使用相同画布和坐标；脚本统一裁切和缩放。透明底或与角色颜色区分明显的纯色底效果较好。图片已有文字时跳过加字。关键帧 JSON、专辑清单和素材路径写法见 [配置示例](references/generation.md)。

## 整理投稿文件

让助手把已确认的成品、专辑文案、每张表情的含义词及来源整理为 `project.json`。清单顺序即投稿顺序。静态成品先处理到目标尺寸，动态成品使用已合成的 GIF。可提供专门的封面、图标、横幅及赞赏原图；缺少专用图时会使用角色图或首张表情适配，请检查效果。

```bash
python scripts/wechat.py build ../my-stickers/project.json ../my-stickers/delivery
python scripts/wechat.py check ../my-stickers/project.json ../my-stickers/delivery
```

选择新的输出目录。成功后，ZIP 中包含本轮主图、配套图、上架文案、投稿清单、预览、本地校验报告和来源记录。来源文件以文件名、大小和 SHA-256 标识；工具名称与日期按你填写的信息记录。原始素材、私有提示词和项目清单自行留档。

程序检查已配置的数量、文案长度、文件尺寸、格式、大小、指定配图的透明度，以及动态主图的多帧与无限循环设置。失败会返回非零状态，详情见 `validation.json`。能完成渲染时保留作品预览；渲染前出错时查看 HTML 诊断页。只有成功结果中的 `archive` 才是本轮成品；若在已有目录重试，旧 ZIP 会保留到新包成功写完。

角色一致性、抠图边缘、字体和素材授权、动画观感、AI 声明及赞赏资格仍需人工核对。微信后台由创作者自行提交。平台来源、核验日期和待确认项见 [微信规格记录](references/wechat-spec.md)。

## 许可

项目代码采用 [MIT 许可证](LICENSE)。静态处理代码的改写来源和原许可见 [第三方说明](THIRD_PARTY_NOTICES.md)。字体、角色与其他自备素材分别遵循其授权。
