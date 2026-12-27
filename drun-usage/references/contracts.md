# 接口资产、契约与覆盖率

适用于 HTTP 项目。原有独立 request、invoke、sleep 和 `drun w` 保持原用法。使用严格契约前安装 `drun[contracts]`，源码开发环境可用 `pip install -e '.[dev]'`。只有 warn 时遇到校验器不可用，会显示 unsupported。strict 无法验证时阻止通过。

## 1. 从项目根登记文档

使用已审阅、已脱敏的本地 JSON 或 YAML。项目根以 apis/catalog.yaml 所在目录的上级为准。目录外的引用、远端引用和 YAML 别名不会自动加载。文档中的服务器地址、认证、示例和默认值均不会变成实际请求数据。

```bash
drun api import contracts/order.json --namespace shop --json
drun api import contracts/order.json --namespace shop --apply
drun api check
drun api list --json
drun api show shop.getOrder --json
drun api scaffold shop.getOrder
drun api refs shop.getOrder --path tcases --json
drun api sync --json
drun api sync --apply
```

import 默认仅预览。apply 登记文件路径并更新 apis/catalog.lock.json 中的指纹。已有 catalog 更新会重新序列化 YAML，建议先纳入版本控制。sync 读取本地来源，不下载或覆盖接口文档。存在移除项时阻止更新锁文件，先核对引用和 Git 差异，必要时在 catalog 的 aliases 中声明旧 ID 到新 ID 的映射，审核后手工更新锁文件的失效条目。锁文件用于发现变更，执行以实际来源为准。scaffold 仅输出骨架，需要自行补齐变量、业务断言和权限要求。

可直接手工建立 apis/catalog.yaml，所有路径相对于项目根。

```yaml
version: 1
sources:
  - {namespace: shop, type: openapi, path: contracts/order.json}
  - {namespace: old, type: drun, path: apis/legacy.yaml}
defaults:
  contract: {request: warn, response: warn}
aliases: {shop.readOrder: shop.getOrder}
```

OpenAPI 3.0、3.1 的操作以 namespace.operationId 标识，缺失 operationId 时使用方法和路径生成候选 ID，按 list 的输出引用。Swagger 2.0 提供基础参数、body、produces 和响应 schema 转换。可选 overrides 为文件路径列表，每个文件的 apis 下按完整 ID 指定规范化定义的补丁。对象递归合并，数组整体替换，禁止通过补丁变更 method、path 或默认请求头。生成器不会修改用例。

手工资产 apis/legacy.yaml 示例。只在手工资产使用非敏感的静态 default_headers，步骤同名头不区分大小写覆盖。变量与认证留在环境或用例中。

```yaml
apis:
  read:
    method: GET
    path: /orders/{id}
    parameters:
      path:
        id: {required: true, schema: {type: string}}
      query:
        limit: {required: true, schema: {type: integer, minimum: 1}}
    responses:
      "200":
        content:
          application/json:
            schema:
              type: object
              required: [status]
              properties:
                status: {type: string}
      "404":
        schema: {type: object, required: [error]}
```

## 2. 绑定与执行

```yaml
config:
  name: 查询已支付订单
  base_url: ${ENV(BASE_URL)}
  variables: {order_id: A12}
  contract: {request: strict, response: strict}
steps:
  - name: 查询订单
    request:
      api: old.read
      path_params: {id: $order_id}
      params: {limit: 1}
    check:
      - eq: [status_code, 200]
      - eq: [$.status, paid]
```

request.api 与 method、path 互斥。path_params 传原始值，每段编码一次。原用例也可以保留 method、path，增加步骤级 `contract: {api: old.read, response: strict}`。关联模式核对方法和路径，不改写请求。配置优先级为 r --contract、步骤、config、目录默认、绑定时默认 warn。未绑定的步骤不启用校验。

```bash
drun c tcases --json
drun r tcases -dry-run --json -secrets mask
drun r tcases --contract strict --record --all --json -secrets mask
```

- off 跳过，warn 保留诊断，strict 请求违规不发送，响应违规不提交提取、保存或导出，不因契约失败重发。原有业务 check 仍决定业务结果。c 与预演不调用自定义 Hook，动态值可能 deferred，运行时重新检查。
- 负向用例在步骤 contract 下设置 `request: strict` 与 `expect_violations: [{location: body, path: /amount, keyword: minimum}]`。只放行完全命中的预期违规，仍需显式断言返回状态码和业务错误。支持 path、query、header、cookie、body 等位置，路径用 JSON Pointer。
- 响应按精确状态、4XX 等范围、default 顺序匹配。响应状态在契约里合法仍需业务断言。轮询默认检查最终响应，可设置 `poll_scope: each`。stream 请求可增加 `contract.stream.events`，事件名对应含 schema 和可选 required 的对象，外部文件路径相对于项目根。SSE 事件和 HTTP JSON 分开处理。
- 支持本地 JSON Pointer、常用类型、嵌套对象、数组、组合规则、3.0 nullable 及读写方向必填差异。复杂参数序列化、自定义 Schema 方言、discriminator、二进制内容校验、任意 format 语义不保证支持。文档检查偏向可执行契约，不能替代完整规范审计。仅使用可信文档与正则。
- 任务记录包含依赖摘要，接口或策略变化后重新运行。恢复继续遵循只读限制。独立宿主的静态单步白名单保持原状。服务身份和授权策略由宿主负责。

## 3. 变更分析

```bash
drun api diff --base contracts/old.json --head contracts/new.json --json
drun api diff --base-ref HEAD --json
drun api impact --path tcases --base-ref HEAD --json
drun r tcases --impacted --base-ref HEAD -dry-run --json -secrets mask
```

基线提交需包含 catalog 和其所有引用。先检查 changes、cases、uncovered、unknown。已确认范围后才移除 -dry-run。会执行选中的整个用例，包括其中的写操作。无法识别的目标阻止自动影响执行。--changed 和 --changed-recursive 仍按文件与依赖选择，--impacted 使用语义变化，并跟踪间接调用。文档注释变化默认不触发。风险分类为启发式筛选，复杂差异保留 unknown。新增接口、删除接口、别名和共享模型需结合调用链审阅。

## 4. 证据与门禁

```bash
drun coverage design --path tcases --json
drun coverage report --run RUN_ID --json
drun coverage report --since 7d --json
drun coverage gaps --run RUN_ID --json
drun coverage diff --base RUN_A --head RUN_B --json
drun coverage report --run RUN_ID --min-sent 90 --json
```

design 对显式关联去重，推断、无效和未知单列。运行快照位于 .drun/runs/RUN_ID/coverage.json，需要 --record。按已登记接口范围统计，不把普通独立请求推断为已验证。仅在收到响应或宿主确认时认定发送，网络异常计入 unknown。无分母的 percent 为 null。跨批次按环境、契约和统计范围分组，禁止合并不同分组。门禁通过退出 0，阈值未达到退出 1，配置异常退出 2。

- sent、received、contract、passed 分别表示已确认发送、收到响应、响应契约均通过、含断言并通过。明细保留失败尝试，按接口去重。fields 只计校验通过分支的实际字段，observed 表示已出现，assertions 来自实际执行的直接路径断言。提取变量不算断言。
- 参数统计覆盖声明的路径、查询、请求头等和顶层请求体字段。状态码按分支统计。响应字段按可枚举属性与数组叶子路径去重。递归引用、oneOf/anyOf 分支和复杂表达式不能据此推断完整字段覆盖。negative 需要明确的 required 负向预期和成功的状态码断言。
- changed、verified_breaking 需要 --impacted。高风险字段必须在步骤中用 `contract.verifies` 将 diff 输出的 field 指针映射到已审核的 check ID。请求和响应严格通过、步骤通过且该断言通过才计入。方法与路径变更可通过显式状态码断言验证。绑定关系本身仍需人工复核。
- api 与 coverage 的 --json 使用 drun.assets.v1，原 c、r、q、schema 保留 drun.agent.v1。通过 drun schema --json 读取两种结构。运行失败时先核对 outcome、category、contract、source_file 和 source_line，禁止为通过而自动降低契约或改写预期。
