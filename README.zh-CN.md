# Drun · 给开发者和 AI Agent 的 API 测试框架

[English](README.md) · [中文文档](https://devliang24.github.io/drun/#/docs/getting-started) · [示例](examples/README.md) · [版本记录](RELEASES.md)

用 YAML 定义请求、提取变量和断言。开发者可以在终端或 CI 中执行同一组用例，Agent 可以从 JSON 中读取失败位置，团队可以直接查看 HTML 报告。

## 先跑一次本地测试

在 Python 3.10 及以上的独立环境中执行以下命令。

```bash
git clone https://github.com/Devliang24/drun.git
cd drun
python -m pip install -e .
python examples/demo.py --report demo.html
```

演示只访问本机随机端口。脚本在临时副本里把健康检查的预期值改错，输出失败步骤的位置，再恢复原始断言。最后会看到 3 条用例通过。用浏览器打开 demo.html 即可查看报告。再次运行时请换一个新文件名。

| 用例 | 观察重点 |
| --- | --- |
| [服务状态](examples/tc_health.yaml) | HTTP 200 和响应体的 state 是否同时满足预期 |
| [异步任务](examples/tc_workflow.yaml) | 提取任务 ID 后轮询，直到状态变为 done |
| [流式对话](examples/tc_stream.yaml) | 校验 SSE 结束标志及输出长度，使用合成数据，无模型费用 |

## 让 Agent 辅助排查

```bash
drun schema --json
drun c examples --json
drun r examples -env-file examples/demo.env -dry-run --json -secrets mask
```

先看计划中的目标、实例数和运行时变量，确认请求范围后再执行。检查退出码与 outcome。即使 ok 为 true，测试断言仍可能失败。用 source_file 和 source_line 对照接口契约判断问题，避免为通过测试而放宽断言。

## 迁移与复跑

- v10 移除了 repeat 和 retry_backoff。失败重试用 retry，固定次数执行用 config.parameters。
- retry 为 3 时最多请求 4 次。对象形式中的 max 包含首次请求。写操作重试前须确认幂等性。
- 只读轮询用 poll。--no-retry 不会取消独立轮询。
- 加 --record 记录运行摘要。使用 drun history 查看，先核实未确认的写入结果再决定如何处理。
- 详细命令和约束见 [Agent 指南](drun-usage/references/agent-usage.md)。

[贡献指南](CONTRIBUTING.md) · [安全说明](SECURITY.md) · [MIT 许可证](LICENSE)

## 可选接口资产与契约校验

安装 `drun[contracts]` 后，在项目根使用 `drun api import contracts/order.json --namespace shop` 预览本地文档，核对后追加 `--apply`。使用 `drun api list` 和 `drun api scaffold shop.getOrder` 查看资产、生成骨架。原生请求和 `drun w` 继续可用。使用 `drun api impact --base-ref HEAD` 分析变化，使用 `drun coverage design --path tcases` 检查关联范围。详见[契约、变更与覆盖率指南](drun-usage/references/contracts.md)。

## 给 AI 助手安装 Drun Skill

从 10.3.0 起，在项目根目录执行 `drun skill install`，然后运行 `drun skill doctor`。默认安装到 `.agents/skills/drun-usage`。使用 Claude Code 时加 `--agent claude`。需要用户级安装时显式加 `--scope user`。执行 `python -m pip install -U drun` 后，单独运行 `drun skill update`。详见[手动安装迁移、更新和卸载](drun-usage/references/agent-usage.md#skill-management)。
