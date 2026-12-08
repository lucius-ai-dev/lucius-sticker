---
name: lucius-sticker
description: Plan, create, process, validate, preview, and package original WeChat sticker sets from a text idea, character reference, creative brief, or existing artwork. Use for 微信表情包、角色表情、静态贴纸、GIF表情和微信表情开放平台素材；不用于自动投稿或未经授权的现有IP二创。
---

# Lucius Sticker

Create an original sticker set with as few paid or irreversible steps as possible. Keep generation, deterministic image processing, review, and platform submission as separate stages.

## Start from the user's actual inputs

1. Determine whether the user has only an idea, a character reference, a complete brief, or finished artwork.
2. Treat the user's confirmed character reference and copy as authoritative. Do not redesign them unless asked.
3. Confirm rights: accept original characters, the user's own photos, or material with permission. Stop on unlicensed third-party IP.
4. Read [generation.md](references/generation.md) when planning a set or creating a project manifest.
5. Before preparing upload assets, read [wechat-spec.md](references/wechat-spec.md) and use [wechat-spec.json](references/wechat-spec.json) as the measurable source of truth.

## Confirmation gates

- Confirm the theme, copy, character anchor, and static/dynamic choice before image generation.
- Produce only a small representative sample before a full pack. Regenerate a failed item individually instead of rebuilding accepted items.
- Never call an additional paid API, publish a repository, expose private character files, or submit to WeChat without explicit user authorization.

## Static workflow

Keep generated character art free of text whenever practical. Add Chinese captions deterministically after generation.

```bash
python3 scripts/image.py prepare INPUT OUTPUT --caption "好的" --font /path/to/cjk-font.ttf
python3 scripts/image.py split-sheet SHEET OUTPUT_DIR --rows 2 --cols 3 --captions-json captions.json
python3 scripts/image.py inspect OUTPUT_DIR/stickers
```

Prefer a flat key background not used by the artwork when true transparency is unavailable. White background removal is ambiguous for white characters and must produce a warning for human review.

For static art, normalization may center each sticker independently. Never reuse that behavior for animation frames: dynamic frames require one shared coordinate system, crop, and scale.

## Minimal animation workflow

Use light motion only when one static pose is sufficient. Use keyframes when the action actually changes. Do not invent extra animation complexity.

```bash
python3 scripts/animation.py light INPUT OUTPUT.gif --motion bounce --caption "加油"
python3 scripts/animation.py keyframes frames.json OUTPUT.gif
python3 scripts/animation.py inspect OUTPUT.gif --preview-dir preview/frames
```

All keyframe images in one animation must share a canvas size and coordinate system. The script applies one union crop, scale, and placement to every frame; never normalize frames independently.

## WeChat delivery workflow

Once every sticker is approved, use the project manifest to build the complete submission folder. `wechat.py` reads every measurable platform rule from `references/wechat-spec.json`.

```bash
python3 scripts/wechat.py build PROJECT.json OUTPUT_DIR
python3 scripts/wechat.py check PROJECT.json OUTPUT_DIR
```

The build adapts companion artwork and produces copy, previews, a checklist, a validation report, and a source record. Deliver only the ZIP named by a successful build. A failed build returns a nonzero status and does not replace an earlier ZIP. Review failures separately from manual warnings. Generate reward images only when reward is enabled. Treat fields marked `unconfirmed` as manual checks; do not invent per-sticker thumbnails or claim platform compliance when the current submission UI has not confirmed them.

## Review and delivery

Check character identity, copy, action meaning, transparency, edge quality, reduced-size legibility, and visual difference between stickers. A technical pass is not an aesthetic or platform-approval guarantee.

Run the three offline self-tests after changing processing code:

```bash
python3 scripts/image.py self-test --output-dir build/self-test/image
python3 scripts/wechat.py self-test build/self-test/wechat
python3 scripts/animation.py self-test build/self-test/animation
```

Keep public Skill files separate from private project workspaces. Do not place private references, prompts, source art, or generated packs inside the open-source Skill directory.
