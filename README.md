# trpg-agent

房间制 AI 跑团的**最小可玩 MVP**：一局 30 分钟、AI GM、文字对话、角色卡、区域地图、骰子/检定工具、事件日志。

基线文档：[`docs/spec/baseline/BASELINE_v1.md`](docs/spec/baseline/BASELINE_v1.md)  
黄金局：[`docs/spec/baseline/golden_set.md`](docs/spec/baseline/golden_set.md)

## 本地运行

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --host 127.0.0.1 --port 8900 --reload
```

打开 <http://127.0.0.1:8900>，点“开始一局”。

默认使用 SQLite + 确定性 Mock GM，不需要 API Key。  
在 `.env` 设置 `LLM_PROVIDER=openai_compatible` 和 `DEEPSEEK_API_KEY` 后可使用 DeepSeek。

## 检索“刚才/之前”

上下文会自动加入与当前行动相关的过去事件；指代查询（“刚才/之前/你说过”）会额外回看最近对话。

也可以直接查：

```bash
curl "http://127.0.0.1:8900/api/v1/sessions/1/recall?q=刚才门后有什么"
```

接口默认 `player` 视角：不返回 DM 频道与秘密事件。

## 测试

```bash
pytest -q
```

## 目录

```text
app/
  api/            FastAPI 路由
  application/    用例编排
  domain/         枚举、视图、错误
  infrastructure/ SQLAlchemy、仓库、LLM
  tools/          骰子与游戏工具
  content/        run sheet / 模组
  static/         原生 HTML/JS/CSS
tests/            骰子与黄金局
docs/spec/        规格与基线
```

## 本 MVP 不包含

好友、语音、公开匹配、房主 DM 双频道、墓地、档案上限、举报后台、MySQL/Java/Kafka、微调。

端口 8900 为本地临时验证用；正式使用前需在 `~/Workspace/RESOURCES.md` 登记。
