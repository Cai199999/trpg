# 持久化层与数据库替换方案

> 版本：v0.1  
> 更新：2026-12-02  
> 状态：已完成 PyMySQL、连接池、四库空库迁移、双库测试、跨进程行动租约、事件序号行锁、四库备份与恢复演练；多实例 Job 压测待推进。  
> 上位文档：`01_product_spec.md`、`02_user_account_api.md`

## 0. 结论

MVP 用 SQLite，正式环境用 MySQL 8.0；两者共用同一套 SQLAlchemy 模型、仓库接口与 Alembic 迁移。换库只改 `DATABASE_URL`、迁移执行和少量方言配置，不改 API、应用服务或领域逻辑。

四层边界：

```text
FastAPI 路由 / Pydantic
        ↓
应用服务（用例编排）
        ↓
领域实体 + 仓库协议
        ↓
仓库实现（SQLAlchemy ORM）
        ↓
SQLite / MySQL
```

规则：

- API 层不 import SQLAlchemy 模型。
- 应用服务不写 SQL，不拼字符串查询。
- 只有基础设施层知道数据库方言。
- 账号模块单独成边界，后续可整体换成 Java BFF，不让其他模块直接读用户表。

## 1. 目录结构

```text
app/
  main.py
  config.py                 # DATABASE_URL、池参数、环境
  api/
    deps.py                 # 会话依赖、当前用户
    routes/
      auth.py
      me.py
      characters.py
      rooms.py
    schemas/                # Pydantic 请求/响应
  application/
    account/
      auth_service.py
      preference_service.py
    character/
      character_service.py
      retention_service.py
    room/
      room_service.py
      vote_service.py
    uow.py                  # UnitOfWork
  domain/
    entities/               # dataclass：User、Character、Room、Event...
    enums.py
    repositories.py         # Protocol 接口
    errors.py
  infrastructure/
    db/
      engine.py             # 引擎与方言配置
      session.py            # session_scope
      models/               # SQLAlchemy 2.0 Mapped 模型
      repositories/         # 仓库实现
      migrations/           # Alembic
    auth/
      password.py           # Argon2id
      steam.py              # OpenID / Steamworks 校验
    email/
      sender.py
```

## 2. 数据库抽象

### 2.1 配置

```text
DATABASE_URL=sqlite:///./data/trpg.db
# DATABASE_URL=mysql+pymysql://trpg_agent_app:***@127.0.0.1:3306/trpg_agent_db?charset=utf8mb4
```

- 只从环境变量读连接串，不硬编码。
- `config.py` 暴露 `database_url`、`db_pool_size`、`db_pool_recycle`、`db_echo`。
- `.env` 不提交；`.env.example` 只放占位符。

### 2.1.1 Docker MySQL 的账号 Host

如果 MySQL 运行在 Docker 中，而从宿主机通过 `127.0.0.1:3306` 连接，
MySQL 看到的客户端地址可能是 Docker 网关（例如 `172.18.0.1`）。
此时只创建 `'trpg_agent_app'@'127.0.0.1'` 会得到 `Access denied`。

应创建并授权匹配的 host，例如：

```sql
CREATE USER IF NOT EXISTS 'trpg_agent_app'@'172.18.%'
  IDENTIFIED BY '<与 .env 相同的密码>';
GRANT ALL PRIVILEGES ON trpg_portal.* TO 'trpg_agent_app'@'172.18.%';
GRANT ALL PRIVILEGES ON trpg_coc.*    TO 'trpg_agent_app'@'172.18.%';
GRANT ALL PRIVILEGES ON trpg_dnd.*    TO 'trpg_agent_app'@'172.18.%';
GRANT ALL PRIVILEGES ON trpg_custom.* TO 'trpg_agent_app'@'172.18.%';
GRANT ALL PRIVILEGES ON trpg_test.*   TO 'trpg_agent_app'@'172.18.%';
```

密码包含 `@ : / # %` 等字符时，`.env` 的 URL 中必须做 URL 编码。

### 2.2 引擎

- `engine.py` 根据 URL scheme 设置参数：
  - SQLite：`check_same_thread=False`、WAL、`busy_timeout`。
  - MySQL：`pool_pre_ping=True`、`pool_recycle=3600`、`pool_size`、`max_overflow`。
- **不使用物理外键**：所有 `*_id` 只建普通索引；引用完整性、删除顺序与孤儿数据由应用层负责。
- 业务代码不判断“当前是 SQLite 还是 MySQL”；判断只出现在 `engine.py`。
- 健康检查用 `select(literal(1))`，不写裸 SQL。

### 2.3 会话与 UnitOfWork

- `session_scope()`：一个用例一个事务；成功 commit，异常 rollback。
- `UnitOfWork` 暴露仓库：`users`、`identities`、`preferences`、`characters`、`room_characters`、`rooms`、`votes`、`events`、`scenes`。
- 一个 HTTP 请求一个 UoW；房间动作和事件追加在同一事务。
- 幂等：创建、保留、导出接口接受 `Idempotency-Key`，重复请求返回同一结果。

## 3. 可移植性规则

| 主题 | SQLite | MySQL | 统一做法 |
| --- | --- | --- | --- |
| 主键 | `INTEGER PRIMARY KEY` | `BIGINT AUTO_INCREMENT` | `BigInteger().with_variant(Integer, "sqlite")` |
| 字符串 | TEXT / VARCHAR | VARCHAR | 所有索引列给长度 |
| 布尔 | INTEGER | TINYINT(1) | `Boolean` |
| JSON | JSON1 | JSON | `sa.JSON`；不在数据库里做方言 JSON 查询 |
| 时间 | TEXT | DATETIME(6) | 全部存 UTC；`DateTime(timezone=True)`；应用层转换 |
| 外键 | 无 | 无 | 不使用物理外键；应用层维护引用完整性与删除顺序 |
| 枚举 | TEXT + CHECK | VARCHAR | `VARCHAR + Python Enum`，不用数据库 ENUM |
| 大小写唯一 | NOCASE（仅 ASCII） | `utf8mb4_0900_ai_ci` | 存 `*_normalized` 列并加唯一索引 |
| Upsert | `ON CONFLICT` | `ON DUPLICATE KEY` | 事务内 select + insert/update，捕获 `IntegrityError` |
| 行动锁 | 进程内锁 | `room_action_lock` 租约 | 主键抢占 + 过期；事件序号用 `SELECT ... FOR UPDATE` |
| 全文检索 | FTS5 | FULLTEXT | MVP 不用；后续独立搜索服务 |
| 分页 | 键集 | 键集 | `(updated_at, id)` 游标，不用大偏移 |
| 大字段 | TEXT | LONGTEXT | `Text`，不建索引 |
| 权重 | NUMERIC | DECIMAL | `Numeric(2,1)` |

### 3.1 ID

MVP 用 `BIGINT` 自增：

- MySQL：`BIGINT AUTO_INCREMENT`。
- SQLite：用 `with_variant(Integer, "sqlite")` 走 `INTEGER PRIMARY KEY`。
- 如果后续多服务同时写入，再换 ULID/UUID；那是数据迁移，不是当前目标。

### 3.2 唯一与大小写

- 邮箱：存 `email_normalized`（小写、去空格），唯一索引。
- 房间号：存 `code_normalized`（大写或小写统一），唯一索引。
- 不使用 MySQL collation 或 SQLite `NOCASE` 做业务唯一性。

### 3.3 时间

- 所有时间存 UTC；API 返回 ISO 8601。
- MySQL 的 `DATETIME` 不带时区，应用层统一转换。
- 不用数据库默认时间函数；由应用写入 `datetime.now(timezone.utc)`。

### 3.4 JSON

- 偏好、角色卡、事件 payload、审批报告用 `sa.JSON`。
- MVP 不在数据库里做 JSON 路径查询；需要筛选的字段提成普通列。
- 事件 payload 的 schema 由应用校验，数据库只存 JSON。

### 3.5 Upsert 与并发

- 选票、幂等键、唯一身份：先查再插，捕获 `IntegrityError`，返回冲突或重试。
- 不写 `INSERT OR REPLACE` / `ON DUPLICATE KEY UPDATE` 的业务分支。
- 事件序号：MVP 用全局自增 `event.id` 排序；如果必须每房间连续 `seq`，用 `room.last_event_seq` 计数行并在同一事务更新，SQLite/MySQL 都能工作。

## 4. 迁移与测试

### 4.1 Alembic

- 单一迁移链，SQLite 与 MySQL 共用。
- `render_as_batch=True`，兼容 SQLite 的 ALTER 限制。
- `compare_type=True`，避免类型漂移。
- 统一约束命名：`pk_`、`uq_`、`ix_`、`ck_`；不使用 `fk_` / 物理外键。
- 生产变更走 expand/contract：先加列/表，再回填，再删旧列。

### 4.2 测试矩阵

| 测试 | SQLite | MySQL 8.0 |
| --- | --- | --- |
| 单元测试（假仓库） | ✅ | — |
| 仓库集成测试 | ✅ | ✅ |
| Alembic upgrade head | ✅ | ✅ |
| API 冒烟 | ✅ | ✅ |
| 并发/唯一约束 | 基础 | ✅ 重点 |

- 本地默认 SQLite；需要验证方言时用独立 MySQL 测试库。
- CI 起 MySQL 8.0 容器跑集成测试；不使用共享 3306 做测试，不碰他人库。
- 迁移测试从空库升级到 head，再 downgrade 一级、再 upgrade。

### 4.3 备份

- SQLite：定期复制 `.db` 文件；备份前 `VACUUM INTO` 或停写。
- MySQL：`scripts/mysql_backup.py --backup`：
  - `mysqldump --single-transaction` 四库；
  - gzip + manifest（sha256）；
  - 临时 0600 defaults 文件传密码，不进入命令行；
- 恢复：
  - `scripts/mysql_backup.py --restore <dir> --source coc --database test --yes`；
  - 恢复会覆盖目标库同名表，必须显式 `--yes`；
  - 已用 `trpg_test` 完成恢复演练，恢复后版本/表数/无外键校验通过。

## 5. 事务与事件日志

- 一个用例一个事务：状态变更与事件追加同事务提交。
- 事件表只追加；不更新、不删除。
- 事件排序：MVP 用全局 `event.id`；每房间时间线用 `WHERE room_id=? ORDER BY id`。
- 重试：唯一约束冲突时重新读取，不盲目重放。
- 未来接 Kafka：事件表 + outbox producer；业务代码不直接依赖 Kafka。

## 6. 账号模块边界

- 账号模块只通过 `AccountService` 暴露能力：注册、登录、访客升级、偏好、角色库。
- 游戏/房间模块只拿 `user_id`，不直接查 `user` 表。
- 后续 Java BFF 接管账号时：
  - Java 实现同一套 HTTP 契约；
  - Python 通过 HTTP 或 JWT 校验调用；
  - 一个表只有一个服务写入，不做跨服务共享表。
- `user_id` 作为稳定外部标识，不随服务迁移变化。

## 7. 配置示例

```text
# 本地
DATABASE_URL=sqlite:///./data/trpg.db
DB_ECHO=false

# 预发 / 生产
DATABASE_URL=mysql+pymysql://trpg_agent_app:***@127.0.0.1:3306/trpg_agent_db?charset=utf8mb4
DB_POOL_SIZE=10
DB_MAX_OVERFLOW=20
DB_POOL_RECYCLE=3600
```

MySQL 约定：

- 字符集 `utf8mb4`，排序规则 `utf8mb4_0900_ai_ci`。
- 时区 UTC。
- 独立库 `trpg_agent_db`、独立账号 `trpg_agent_app`；不用 root，不写 `geo_ai_db`。

## 8. 验收清单

- [ ] 同一套仓库测试在 SQLite 和 MySQL 8.0 通过。
- [ ] Alembic 从空库升级到 head 在两边通过。
- [ ] API 层不 import SQLAlchemy。
- [ ] 应用服务不出现裸 SQL。
- [ ] JSON、时间、唯一约束、分页在两边行为一致。
- [ ] SQLite 切 MySQL 只改 `DATABASE_URL` 与迁移，不改业务代码。
- [ ] 账号模块可被 Java BFF 替换，不出现跨服务共享表。
- [ ] 状态变更与事件追加同事务。
- [ ] SQLite 文件备份、MySQL 单库 dump 恢复演练通过。

## 9. 下一步

1. 确认分层与目录结构。
2. 写 SQLAlchemy 2.0 模型与仓库协议。
3. 写 Alembic 初始迁移。
4. 建 SQLite / MySQL 双环境测试矩阵。
5. 再写房间 API 与事件 payload schema。
6. 以上完成后再开始编码。
