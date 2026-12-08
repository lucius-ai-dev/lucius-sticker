# Third-party notices

This project is distributed under the MIT License. Portions of the static sheet extraction and background cleanup implementation are adapted from the following MIT-licensed project.

## MemeSticker

- Source: https://github.com/shanliuling/meme-sticker
- Reviewed revision: `1175ca1`
- Copyright: Copyright (c) 2026 shanliuling
- License: MIT
- Adapted source: `scripts/sticker_sheet_lib.py`
- Adapted concepts/functions: edge-background estimation, gutter-density boundary detection, connected-edge key removal, soft alpha cleanup, color decontamination, static-canvas normalization, diagnostics, and preview generation.
- Changes: consolidated into one CLI; supports arbitrary row/column grids and counts; outputs configurable canvas sizes; adds deterministic Chinese caption layout, single-image preparation, directory inspection, and an offline self-test; removes the fixed two-sheet/12-sticker workflow.

The full MIT permission notice for MemeSticker is reproduced below:

> Permission is hereby granted, free of charge, to any person obtaining a copy
> of this software and associated documentation files (the "Software"), to deal
> in the Software without restriction, including without limitation the rights
> to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
> copies of the Software, and to permit persons to whom the Software is
> furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all
> copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
> IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
> FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
> AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
> LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
> OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
> SOFTWARE.

The following MIT-licensed projects informed the workflow but no source code from them is currently shipped. If code is copied in a later phase, this file must identify the exact files/functions and preserve their copyright notices.

- ray-sticker-shop — https://github.com/imraywang/ray-sticker-shop — revision `d274a88` — Copyright (c) 2026 Ray Wang. Informed the GIF loop/size validation and submission-asset packaging workflow.
- gif-factory — https://github.com/WoYun520/gif-factory — revision `e89003a` — Copyright (c) 2026 WoYun520. Informed shared animation coordinates, union bounds, and simple light-motion workflow.
- codex-visual-asset-skills — https://github.com/DwDestiny/codex-visual-asset-skills — revision `6c446ea` — Copyright (c) 2026 DwDestiny. Informed reference-image and human-review workflow boundaries.

Fonts, generated images, character art, music, and other media are not covered merely because the code is MIT-licensed. Their licenses must be checked separately.

