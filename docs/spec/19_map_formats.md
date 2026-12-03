# 地图格式：zone 与 grid

> 版本：v1.0  
> 更新：2026-12-03  
> 状态：CoC / 自定义使用 zone；DnD 使用 grid 占位，导入格式预留

## 0. 结论

- **CoC / 自定义**：继续使用区域（zone）地图，可点击区域查看按时间/标签/线索生成的详情。
- **DnD**：使用网格（grid）地图占位，参考 Foundry VTT 等 VTT 的常见“场景 + 网格 + token 坐标”思路，自研简化格式。
- 当前不接入 FVTT 运行时，也不导入 `.fvtt`/`.json` 场景；只预留数据结构与渲染入口。

## 1. zone 地图

```json
{
  "map_mode": "zone",
  "zones": [
    {"id": "entrance", "name": "一层入口", "kind": "town", "visible": true,
     "detail": "入口处的地面被雨水打湿。"}
  ],
  "tokens": [
    {"id": "player", "name": "你", "position": "entrance", "visible": true}
  ]
}
```

- `visible=false` 的区域对玩家显示为迷雾。
- `detail` 可省略；详情接口会按当前时间、故事标签、已发现线索补全。
- 玩家没有直接移动按钮，位置由 `move_token` 工具更新。

## 2. grid 地图（DnD）

```json
{
  "map_mode": "grid",
  "grid": {"width": 12, "height": 9, "cell_ft": 5},
  "zones": [],
  "tokens": [
    {"id": "player", "name": "你", "position": "village", "visible": true, "x": 2, "y": 7}
  ]
}
```

- `width/height` 为格子数，`cell_ft` 为每格尺数。
- token 使用 `x/y` 网格坐标；`position` 保留给剧情/区域映射。
- 第一版只渲染网格与 token 占位；战斗移动、墙体、光照、视野、先攻条后置。
- 生成式 DnD 故事也会输出 `map_mode=grid` 的简单场景。

## 3. 与 VTT 的关系

- 参考常见 VTT 的“scene / grid / token / wall / light”分层，但不复制其实现或素材。
- 预留导入方向：
  - `grid`：尺寸、格距、token 坐标；
  - `walls`：线段或格子墙；
  - `lights`：光源位置与半径；
  - `tiles`：背景图/贴图（需版权校验）。
- 导入器必须做路径安全、文件大小、图片版权与内容审核；当前不开放上传。

## 4. 渲染

- 前端按 `map.mode` 分支：
  - `zone`：区域卡片 + token 分组 + 点击详情；
  - `grid`：CSS 网格 + token 坐标占位。
- 地图数据仍由房间快照/场景保存，事件日志可回放。

## 5. 待办

- FVTT 风格场景导入（只读、格式校验）。
- 网格移动、距离/掩体、先攻。
- 背景图/贴图上传与 MinIO 存储。
- 地图详情与 LLM 场景生成联动。
