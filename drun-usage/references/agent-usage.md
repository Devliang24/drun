# Agent Usage

适用于在 pi、Claude Code、Codex CLI 或其他 Agent Skills 兼容工具中启用 `drun-usage`。

## 推荐结构

`drun-usage` 是一个标准 skill 目录：

```text
drun-usage/
├── SKILL.md
└── references/
```

## pi coding agent

全局启用：

```bash
mkdir -p ~/.agents/skills
ln -s /path/to/drun/drun-usage ~/.agents/skills/drun-usage
```

也可以放到 pi 专用目录：

```bash
mkdir -p ~/.pi/agent/skills
ln -s /path/to/drun/drun-usage ~/.pi/agent/skills/drun-usage
```

项目内启用：

```bash
mkdir -p .agents/skills
ln -s /path/to/drun/drun-usage .agents/skills/drun-usage
```

启用后重启 pi，或在交互界面执行 `/reload`。需要强制触发时可使用：

```text
/skill:drun-usage 帮我写一个登录后查询用户信息的 drun YAML
```

## Claude Code

Claude Code 常见全局 skill 目录是 `~/.claude/skills`：

```bash
mkdir -p ~/.claude/skills
ln -s /path/to/drun/drun-usage ~/.claude/skills/drun-usage
```

如果项目内维护 Claude Code skill，可放在项目约定的 `.claude/skills` 目录：

```bash
mkdir -p .claude/skills
ln -s /path/to/drun/drun-usage .claude/skills/drun-usage
```

重启 Claude Code 或刷新上下文后使用。

## Codex / OpenAI coding agents

Codex 环境的 skill 发现目录可能随版本和配置变化。如果当前 Codex harness 支持 Agent Skills，可把 `drun-usage` 放到它配置的 skills 目录，例如：

```text
~/.codex/skills/drun-usage
```

如果当前环境不会自动发现 skills，就在项目 `AGENTS.md` 或用户提示中显式要求：

```text
当用户提到 drun YAML、drun r、drun c、drun q、drun o 或 drun 排障时，请先读取 drun-usage/SKILL.md，并按其中 reference 执行。
```

## 通用 Agent 使用方式

任何不能自动发现 skill 的 Agent，都可以用显式提示触发：

```text
请先读取 drun-usage/SKILL.md。然后帮我写一个 drun YAML，并给出 drun c 和 drun r 命令。
```

排障时可以这样说：

```text
请先读取 drun-usage/SKILL.md。这个 drun YAML 报错了，请按 drun 的当前 DSL 修复，不要使用未实现字段。
```

## Agent JSON 模式

Coding agent 优先使用结构化输出，避免从 Rich 文本中解析结果：

```bash
drun c tcases/tc_login.yaml --json --quiet
drun r tcases/tc_login.yaml -env dev --json --quiet
drun r tcases/tc_login.yaml -env dev --json --quiet --all
drun r tcases/tc_login.yaml -env dev -dry-run --json --quiet
drun q https://api.example.com/ping --json
drun schema --json
```

`--json` 会让 stdout 保持合法 JSON；日志、warning 和人类摘要不应混入 stdout。统一 envelope 字段：

```json
{
  "schema_version": "drun.agent.v1",
  "ok": true,
  "command": "run",
  "outcome": "passed",
  "data": {},
  "error": null
}
```

对 `drun r --json`：默认只输出失败 case；需要完整结果时加 `--all`。失败 step/check 会尽量包含 `source_file` 和 `source_line`，便于 agent 直接编辑 YAML。响应体会包含 `size_bytes`；需要限制体积时使用：

```bash
drun r tcases/tc_login.yaml -env dev --json --quiet --max-response-size 4096
```

只重跑 git 变更相关 YAML 时使用：

```bash
drun r . -env dev --changed --json --quiet
```

`--changed` 会运行 changed YAML，以及**直接 invoke** 这些 YAML 的文件；不会做传递依赖展开。没有 changed YAML 时会返回 `changed_error` envelope。

需要让 agent 了解 JSON contract 时，可读取：

```bash
drun schema --json
```

## 推荐工作流

1. 用户描述接口、请求体和期望结果。
2. Agent 读取 `drun-usage/SKILL.md` 和必要 reference。
3. Agent 生成完整 YAML。
4. Agent 执行 `drun c <file> --json --quiet`。
5. Agent 执行 `drun r <file> -env dev --json --quiet`。
6. 如果运行失败，Agent 根据 JSON 中的 `source_file` / `source_line` / `checks` / `response` 修复 YAML。
7. 需要完整上下文时重跑 `drun r <file> -env dev --json --quiet --all`。

## 任务执行与恢复

先用相同路径、筛选条件和环境预览，再按实例核对结果。建议给用例设唯一的 `config.id`，步骤和断言设各自的 `id`。参数化实例使用从 1 开始的序号，调整参数顺序后需要重新验收。

```sh
drun r tcases -dry-run -secrets mask --json
drun r tcases --record --progress --json --summary-only -secrets mask -snippet off
drun history
drun history "$RUN_ID"
drun r tcases --resume "$RUN_ID" --json -secrets mask -snippet off
drun r tcases --rerun "$RUN_ID" --json -secrets mask -snippet off
drun history "$RUN_ID" --diff "$OTHER_ID"
drun history --older-than 30
```

- stdout 解析 JSON，stderr 接收进度及运行编号。判断框架调用成功后，仍要检查 outcome、用例失败、跳过及未启动数量。用 `--all` 获取成功用例详情。摘要模式只缩减输出。
- `--record` 将本地清单和步骤回执写入当前目录的 `.drun/runs`。提取值只在实例内存中使用，不写入历史或 .env。记录与重放均不能搭配 `-persist-env`。跨实例输入应显式提供。历史格式或输入指纹变化后应重新预览，确认允许执行后才建立新基线。
- `drun history "$RUN_ID" --handoff` 返回 `drun.handoff.v1`，沿当前分支合并父子运行。先看 execution，再看 outcome 和 next_actions。finished 只表示实例执行结束。未开始可 resume，失败可按决策 rerun，check_receipt 须先核对外部回执，review 需人工判断。子运行未触及的实例保留原状态。不同分支不会自动合并。
- 摘要仅提供失败与结果未知的步骤证据。用 `drun history "$RUN_ID" --handoff --instance 'audit#1'` 展开单个实例的步骤回执。按 next_actions 里的 run_id 和 instance 选择 `drun r tcases --rerun "$RUN_ID" --instance 'audit#1' --no-retry --json -secrets mask -snippet off`。未启动实例使用 `--resume`。两者都产生子运行，接着核对子运行的 handoff。
- 示例中的 lookup 不依赖创建操作，能自行查询现有数据。实际需要 Cookie、角色共享值或登录态时，必须声明这些依赖。无法安全重建时先查已有回执，再单独设计只读查询。

```yaml
config: {id: audit, name: audit, base_url: "https://example.invalid"}
steps:
  - id: create
    name: create
    request: {method: POST, path: /items}
  - id: lookup
    name: lookup
    depends_on: []
    request: {method: GET, path: /existing}
    extract: {item: "$.id"}
  - id: verify
    name: verify
    depends_on: [lookup]
    request: {method: GET, path: "/items/${item}"}
    check:
      - eq: [status_code, 200]
```

首次执行仍按原顺序。若仅 verify 失败，复跑按原顺序执行 lookup 和 verify。未声明依赖时保守重建会话，复跑目标的前置步骤若未声明依赖则保留其之前的步骤。会检查可识别的提取值引用，动态依赖仍需显式声明。只允许 GET、HEAD、等待和通过递归检查的只读 invoke。所需步骤涉及写请求、上传、文件输出或自定义 hook 时阻止重放。并发仍要求独立只读实例。
- 对比按实例 ID 显示状态变化，子运行中没有的实例显示为空。清理先预览，明确需要删除时再追加 `--delete`，未完成的运行保留。
- `--workers 4 --rate 10` 允许最多 4 个独立只读实例并行，共用每秒 10 次的启动频率限制。并行与 failfast 互斥。GET 接口的实际副作用由调用者核实。
- `--changed` 检查工作区改动和直接引用，`--changed-recursive` 追踪间接 invoke。CSV 参数及 hook 也影响选择。动态路径需人工核对。
- `drun notify report.json email` 预览已保存的 RunReport，另支持 feishu、dingtalk。仅在确认发送范围后加 `--send`。已有 run 通知配置仍生效。避免在用例名称、ID、路径及输出中放置秘密。

## 多角色和流式响应

环境 YAML 用 `actors` 声明角色，每个角色配置自己的 base_url、headers、variables。用例内同一角色复用客户端，角色请求使用以单斜杠开头的相对路径，关闭自动重定向。共享参数和环境仍可被模板读取，敏感值不要放到共享变量中。角色步骤通过 `share: [order_id]` 显式共享成功提取的业务 ID。

```yaml
# env/test.yaml
actors:
  viewer:
    base_url: https://viewer.example.invalid
  operator:
    base_url: https://ops.example.invalid
```

```yaml
config: {name: 查询状态, id: ORDER}
steps:
  - name: 查看任务
    actor: viewer
    id: STATUS
    request: {method: GET, path: /tasks/42}
    poll:
      interval: 1s
      timeout: 30s
      max_attempts: 10
      until: [{eq: ['$.state', done]}]
      fail_when: [{eq: ['$.state', failed]}]
    check: [{id: HTTP_OK, eq: [status_code, 200]}]
```

`poll` 仅支持 GET/HEAD，与 retry、stream 互斥。任一 fail_when 命中即失败，until 全部满足即结束。默认尊重 Retry-After。最后一次响应仍须通过普通 check。

SSE 请求使用 `stream: true`，按需指定 `stream_protocol: chat`、`responses`、`generic` 或 `auto`。建议同时断言 `stream.completed` 和业务内容。可读 `stream.output_text_length`、`stream.usage.total_tokens`、`stream.first_event_ms`、`stream.first_token_ms`。默认采集上限 4 MiB，`stream_limit` 按字节指定，超限需检查 stream.error 和 stream.limit_reason。stream_timeout 控制单次等待，stream_deadline 控制从请求开始的总时间预算，按数据块和流结束检查。--max-response-size 用于裁剪报告正文，诊断字段会保留。

## 嵌入宿主

`drun.agent.embedded.observe(path, read)` 仅接受单个静态 GET 步骤及有 ID 的断言。宿主负责审核资产、限制允许的路径和身份，提供 `read(path, actor)` 并返回含 body 的响应对象。drun 负责执行和断言，不接管宿主登录态、业务授权、归档与写回。

### 运行参数补充

- `--no-retry` 将请求和嵌套 invoke 的最大尝试次数限制为 1。网关重试验证建议同时用服务端记录核对。独立声明的 poll 会继续查询，HTTP 重定向和服务器内部重试也需要单独核对。
- `--actor-rate 2` 为每个 actor 单独限速，未设置角色的步骤共用默认组。与 `--rate` 一起用时同时受两个限制。速率单位为每秒请求发起次数。
- JSON 预览的 `runtime_only` 标注无法静态求值的模板。失败类别见 `summary.failure_categories`。请求 ID 与 trace ID 在响应头存在时写入相应步骤。历史记录仅保存这些标识、断言编号和状态等摘要，请使用不含个人信息的标识。
- `history ID --diff OTHER` 从 ID 到 OTHER 返回 new_failures、recovered、persistent_failures、changes。只有明确失败后通过才算恢复。未参与子运行的实例不能据此认定恢复。
- 新旧历史指纹格式不同，旧记录可查，恢复前请重新生成基线。命令自动生成的输出路径增加随机后缀，显式指定的输出文件仍由调用者负责避免覆盖。

接口目录、request.api、contract.api、--impacted 和覆盖率的命令及限制见 [接口资产与契约](contracts.md)。

## Skill management

Drun 10.3.0 起，内置 Skill 随 Python 包一起发布。五条命令均可加 `--json`，协议为 `drun.skill.v1`。默认项目级，多个项目共用时显式指定 `--scope user`。项目定位优先用 `--project-root PATH`，然后在 Git 边界内按 Drun 标记定位，无法识别时先用 `--dry-run` 核对当前目录。

| --agent | project | user |
|---|---|---|
| shared、codex | .agents/skills | ~/.agents/skills |
| pi | .agents/skills | ~/.pi/agent/skills |
| claude | .claude/skills | ~/.claude/skills |
| opencode | .opencode/skills | ~/.config/opencode/skills |
| generic | .drun-tools | 不支持 |

每个位置下的目标都是 `drun-usage/`。同一物理目录只安装一份。安装后按助手要求重新加载或打开新会话，请助手读出 SKILL.md 的实际路径。目录可发现不代表当前助手已加载。generic 需手动指定入口。

```bash
drun skill list
drun skill install --dry-run
drun skill install
drun skill doctor --agent codex --scope project --json
drun skill update --dry-run
drun skill update
drun skill uninstall --agent shared --dry-run
```

- 手动安装的原版 v10.2.0 或当前完整副本可先执行 `drun skill install --adopt` 再更新。未知文件、软链接或本地修改须先人工核对。用户新增文件会保留，缺失的托管文件用 `drun skill update --repair` 修复。
- 更新仅使用当前 Drun 内置资源。升级 CLI 时先独立运行 `python -m pip install -U "drun[contracts]"`。在有多个 Python 环境的机器上，先核对 `python -m drun.cli skill doctor` 的路径。
- 卸载前确认共享目录影响。非交互调用需经用户许可再加 `--yes`。卸载只移除未被修改的托管文件。自定义文件会留下非托管目录，重新安装前请先另存并移走该目录。
- 诊断默认离线只读。成功返回 0，安全拦截或诊断失败返回 1，参数、资源或运行异常返回 2。`doctor --strict` 将警告视为失败。JSON 中的 `agent_loaded: null` 表示未验证实际加载。
- 安装记录在对应根目录的 `.drun/skills/installations`。遇到中断先停止写入，确认没有运行中的进程，核对 transactions 下的记录和 backups 中对应的 original、receipt.json。保留现场副本，按原路径恢复目录和记录，核对摘要后再移走失效的事务记录或锁，重新诊断。不要把 .drun 目录提交或分发。
