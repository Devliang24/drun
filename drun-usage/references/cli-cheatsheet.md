# CLI Cheatsheet

适用于 Agent 快速选择 `drun` 命令。更详细的行为说明见 execution、debug/convert/export 和 reports references。

## 基础

```bash
drun --help
drun c tcases
drun r tcases -env dev
```

基础运行会先打印 `[RUN PLAN]` 供确认；结束时看 `[ARTIFACTS]` 找 HTML、JSON、Allure、日志和 snippets。

## 运行 Case 或 suite

```bash
drun r tcases/tc_login.yaml -env dev -secrets mask
drun r tsuites/ts_login_flow.yaml -env dev -secrets mask
drun r tcases -env dev -k "smoke and not slow" -secrets mask
drun r tcases:登录,查询资料 -env dev -secrets mask
```

排障时常用：

```bash
drun r tcases/tc_login.yaml -env dev -failfast -secrets mask
drun r tcases/tc_login.yaml -env dev -log-level DEBUG -httpx-logs -secrets mask
drun r tcases/tc_login.yaml -env dev -response-headers -secrets mask
```

Agent/自动化调用优先使用 JSON：

```bash
drun c tcases/tc_login.yaml --json --quiet
drun r tcases/tc_login.yaml -env dev --json --quiet
drun r tcases/tc_login.yaml -env dev --json --quiet --all
drun r tcases/tc_login.yaml -env dev --json --quiet --max-response-size 4096
drun r tcases/tc_login.yaml -env dev -dry-run --json --quiet
drun r . -env dev --changed --json --quiet
drun schema --json
```

- `--json` 保证 stdout 是合法 JSON envelope
- `drun r --json` 默认只输出失败 case，`--all` 输出全部 case
- `--max-response-size` 限制 JSON/报告中的响应体字节数，超出会标记 `truncated`
- `--changed` 运行 git changed YAML 及直接 invoke 它们的 YAML，不做传递依赖展开
- `-dry-run --json` 输出不发请求的结构化执行预览
- `drun schema --json` 输出 agent envelope/schema 说明

## 预览执行计划（dry-run）

```bash
drun r tcases -dry-run
drun r tcases -env dev -dry-run
drun r tcases -k smoke -dry-run -dry-run-limit 50
```

`-dry-run` 只做 YAML 校验、参数展开和 step 预览，不发送 HTTP 请求，不执行 hooks，不生成报告。适合写用例时快速验证结构。

## 环境与变量

```bash
drun r tcases/tc_login.yaml -env dev -secrets mask
drun r tcases/tc_login.yaml -env-file .env.local -secrets mask
drun r tcases/tc_login.yaml -vars tenant=blue -secrets mask
drun r tcases/tc_login.yaml -env dev -persist-env .env.runtime -secrets mask
```

## 单接口调试

```bash
drun q https://api.example.com/ping -check 'status_code=200' -secrets mask
```

POST JSON 示例：

```bash
drun q https://api.example.com/api/login \
  -X POST \
  -H 'Content-Type: application/json' \
  -d '{"username":"alice","password":"secret"}' \
  -check 'status_code=200' \
  -extract 'token=$.data.token' \
  -save-yaml tcases/tc_login_from_q.yaml \
  -secrets mask
```

## 转换与导出

```bash
drun o sample.curl -outfile tcases/from_curl.yaml -placeholders on -redact Authorization,Cookie
drun o traffic.har -output-mode split -outfile tcases/imported.yaml
drun w spec/openapi.json -output-mode split -outfile tcases/api.yaml -placeholders on
drun e curl tcases/tc_login.yaml -steps 1 -redact Authorization,Cookie
drun e curl tcases/tc_upload.yaml -layout multiline -shell sh -redact Authorization,Cookie
```

## 报告与查看

```bash
drun r tcases/tc_login.yaml -env dev -report reports/login.json -secrets mask
drun r tcases/tc_login.yaml -env dev -html reports/login.html -secrets mask
drun r tcases/tc_login.yaml -env dev -allure-results allure-results -secrets mask
drun r tcases/tc_login.yaml -env dev -snippet curl -secrets mask
drun s -reports-dir reports
drun s -host 127.0.0.1 -port 8080 -reports-dir reports
```

## 选择建议

- 先验证 YAML 作者错误：`drun c`
- 执行已有 Case 或 suite：`drun r`
- 单接口临时调试：`drun q`
- 从已有 cURL / HAR / Postman 迁移：`drun o`
- 从 OpenAPI 生成骨架：`drun w`
- 从 Case 反推可复现请求：`drun e curl`
- 查看 HTML 报告：`drun s`

## 本地任务验收

```bash
drun r tcases -dry-run --json -secrets mask
drun r tcases --record --progress --workers 4 --rate 8 --actor-rate 2 --no-retry --json -secrets mask
drun history "$RUN_ID"
drun history "$RUN_ID" --handoff
drun history "$RUN_ID" --handoff --instance 'audit#1'
drun history "$RUN_ID" --diff "$NEXT_ID"
drun r tcases --resume "$RUN_ID" --no-retry --json -secrets mask
drun r tcases --rerun "$RUN_ID" --no-retry --json -secrets mask
drun history --older-than 30
drun notify report.json email
```

并发和自动恢复仅适合独立的只读请求。持久化日志不包含响应正文。通知重发读取 `-report` 产生的文件，预览确认后追加 `--send`。报告清理与运行历史清理范围不同。

接口目录、request.api、contract.api、--impacted 和覆盖率的命令及限制见 [接口资产与契约](contracts.md)。

### 本地 Skill 管理

`drun skill install`、`drun skill update`、`drun skill uninstall` 支持 `--dry-run`，只使用当前安装包。用 `drun skill list` 看目录，`drun skill doctor --strict --json` 做严格诊断。所有命令均可指定 `--agent` 和 `--scope`。
