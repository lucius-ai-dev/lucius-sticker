# 生成与项目配置

## 输入模式

1. 只有主题：先设计专辑定位、名称、常用聊天文案、动作和表情。
2. 有角色参考图：以用户确认的参考图为唯一身份锚点，不重新设计角色。
3. 有完整方案或成品：严格使用现有文案和创意，只补足缺失的技术信息。

先确认创意和角色，再生成少量覆盖不同难度的测试样品。测试通过后才扩展整套。单张失败时只替换该张。

## `project.json`

项目配置由Skill根据自然语言生成，普通用户无需手写。

```json
{
  "version": 1,
  "pack": {
    "name": "专辑名称",
    "mode": "static",
    "intro": "不超过80个汉字",
    "copyright": "不超过10个汉字"
  },
  "character": {
    "references": ["/absolute/path/character.png"],
    "identity_notes": ["必须保留的外观特征"]
  },
  "generation": {
    "sheet_layout": "3x2",
    "key_color": "#00E5FF",
    "text_in_model_output": false
  },
  "assets": {
    "character_source": "character/full-body.png",
    "cover_source": "character/cover.png",
    "icon_source": "character/icon.png",
    "banner_source": "character/banner.png",
    "background": "#D7B780"
  },
  "stickers": [
    {
      "id": "01",
      "caption": "收到",
      "meaning": "收到",
      "action": "点头并比OK",
      "source": "raw/01.png",
      "animation": {"type": "none"}
    }
  ],
  "wechat": {
    "reward_enabled": false,
    "reward_line": ""
  },
  "ai_provenance": {
    "generated": true,
    "tool": "",
    "date": "",
    "source_files_preserved": true
  }
}
```

`caption` 是画面中显示的文字；`meaning` 是微信后台含义词，两者不要混为一谈。

`assets` 可选。未单独提供封面、图标或横幅时，`wechat.py` 会从 `character_source` 派生；若连角色素材也未提供，才回退到第一张表情。为避免横幅带有表情文案，实际项目应优先提供无字的 `character_source`。赞赏素材可用 `reward_guide_source` 和 `reward_thanks_source` 覆盖。

## 静态图原则

- 优先输出真实透明背景。做不到时，使用角色内部不会出现的单一键色背景。
- 避免白色键背景，尤其是白色角色、白色描边或高光。
- 宫格之间保留明确空白沟槽，角色、文字和装饰不能跨格。
- 生图阶段尽量不生成文字，中文由 `image.py` 添加。
- 静态图可以按每张内容边界独立归一；动画帧禁止使用这种处理。

## 字体

用户指定字体时优先使用指定字体，并单独核实字体授权。未指定时，脚本只检测系统已有中文字体，不把系统字体复制进项目或安装包。

## 连续关键帧配置

`animation.py keyframes` 使用简单JSON：

```json
{
  "caption": "出发",
  "duration": 100,
  "content_fraction": 0.78,
  "frames": [
    {"path": "frames/01.png", "duration": 120},
    {"path": "frames/02.png"},
    {"path": "frames/03.png"}
  ]
}
```

`content_fraction` 可选，范围为0.5～0.95；默认0.78。仅在主体明显偏小且仍能保留安全边距时提高。

同一动画的源帧必须使用相同画布尺寸，角色在各帧中的位置变化就是动作本身。脚本只会使用一个联合裁切框和缩放比，不会逐帧居中。

## 私有项目目录建议

```text
private-workspace/
├── project.json
├── sources/
├── character/
├── raw/
├── prepared/
├── preview/
└── submit/
```

私有项目应位于公开Skill仓库之外。

