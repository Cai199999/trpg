# CoC 真实跑团黄金数据集

- `manifest.json`：来源、时长、结构统计与版权说明。
- `stats/`：可提交的结构统计（不含全文）。
- `raw/`、`normalized/`：原始字幕与逐段全文，仅本地使用，已在 `.gitignore` 排除。

重建：

```bash
python scripts/build_coc_golden.py --raw-dir data/golden/coc/raw
```

说明：字幕来自公开 B 站视频，版权归原作者；请勿把 `raw/` 或 `normalized/` 提交或分发。
