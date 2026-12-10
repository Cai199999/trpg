# 盲评网页上云

只部署 `review.html` / `summary.html` 与投票 API，不部署游戏平台。

镜像：`Dockerfile.review`  
持久化：`/data/ratings_store.json`（必须挂持久卷，否则重新部署会丢票）

## 方案 A：Railway（推荐）

1. 在 Railway 新建项目，连接本仓库；
2. 项目会自动读取 `railway.toml`，使用 `Dockerfile.review`；
3. 在服务里添加 Volume：
   - Mount path：`/data`
4. Deploy；
5. 打开：
   - `https://<你的域名>/review.html`
   - `https://<你的域名>/summary.html`

Railway 会自动注入 `PORT`，启动命令已经在 `railway.toml` 里。

## 方案 B：Render

1. 用 `render.yaml` 创建 Blueprint；
2. Render 会创建 Docker Web Service 和 1GB Disk；
3. 打开：
   - `https://<你的域名>/review.html`
   - `https://<你的域名>/summary.html`

Render Disk 属于付费能力；免费实例重新部署会丢票。

## 方案 C：任意 Docker 主机

```bash
docker build -f Dockerfile.review -t trpg-judge-review .
docker run -d --name trpg-judge-review \
  -p 8910:8910 \
  -v trpg-judge-data:/data \
  trpg-judge-review
```

打开 `http://<主机>:8910/review.html`。

## 重要

- 不要把 `data/golden/judge/session-*/mapping.json` 放进公开静态目录；
  当前镜像只复制 `review.html`/`blind_pairs.json` 到服务，服务本身不提供
  `mapping.json`。
- 公开链接没有登录门槛；只发给评审人。
- 投票写入 `/data/ratings_store.json`；重新部署前确认卷仍挂载。
- 导出：`/api/export.csv`，或在统计页点“导出全部评分 CSV”。

## 更新盲评内容

重新生成 session 后：

```bash
python scripts/judge_review_page.py --session data/golden/judge/session-01 --rater rater1
```

然后重新部署镜像即可。若希望保留已有票，请确保 `/data` 卷不变。
