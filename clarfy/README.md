# CarePilot · 售后智能体

本地重构版本：界面与 LLM 流程分目录；默认通过本机 `codex exec` 调用模型；每个工具有独立的调用前、执行后校验。原始仓库：https://github.com/hong356/carepilot 。

## 目录

```text
app/
  ui/                 界面与接口
    api.py            FastAPI、聊天、SSE、会话和轨迹接口
    evidence_api.py   订单图片上传、按订单读取及显示接口
    cli.py            命令行界面
    web/index.html    网页（原生 HTML/CSS/JS）
  llm/                LLM 调用和编排
    codex_exec.py     subprocess 调用 codex exec，解析结构化结果
    workflow.py       Agent 工具循环、回复校验、失败处理
    image_review.py   同一售后上下文内的视觉判定指引（无独立模型调用）
    mock.py           显式离线 Mock（不具备识图能力）
    types.py          统一消息与用量结构
    memory.py         会话历史、摘要和事实
    prompts.py        售后提示词
    guardrails.py     输入与最终回复检查
  tools/              业务工具执行文件
    registry.py       参数校验 → 独立校验器 → 执行 → 结果校验
    orders.py         订单、物流查询
    rules.py          资格查询、售后工单写入
    handoff.py        模拟转人工
    images.py         记录主流程 LLM 的图片判断
  validators/         每个工具独立的 before/after 校验
    common.py         参数、身份、归属、数据格式、提交意图检查
    query_order.py
    query_logistics.py
    check_after_sale.py
    create_after_sale.py
    transfer_to_human.py
    assess_damage_images.py
    image_assessment.py  图片判断字段与枚举校验
  domain/after_sale.py 纯业务规则（与工具执行分开）
  rag/                完整规则文档加载（旧检索算法保留作离线回归，主流程不使用）
  store.py            内存订单及用户仓库
  evidence.py         凭证图片与所属用户/订单元数据存储
  config.py           配置
  trace.py            JSONL 调用轨迹
  api.py / cli.py     原启动命令的兼容入口，实际界面代码在 ui/
data/                 初始订单、用户和 Markdown 政策
tests/                自动化测试
evals/                26 条业务评测及执行器
reports/              评测报告
runtime/              默认会话、轨迹、图片凭证和 Codex 临时运行目录
```

## 启动

需要 Python 3.10+ 和已登录的本地 Codex CLI。

```powershell
python -m pip install -r requirements.txt
Copy-Item .env.example .env
codex login status
python -m uvicorn app.ui.api:app --host 127.0.0.1 --port 8000
# http://127.0.0.1:8000
```

命令行：`python -m app.ui.cli`。原 `app.api:app`、`python -m app.cli` 仍可作为兼容入口。

默认在线使用 Codex CLI。设置进程环境变量 `DEEPSEEK_API_KEY` 后改用 `deepseek-flash`，单次模型调用同时读取订单、完整规则和原图，关闭思考模式；订单查询、资格与金额校验、建单或转人工仍由程序执行。Windows 可运行 `run_deepseek.py`，启动时隐藏输入密钥，不把密钥写入文件。`CODEX_EXECUTABLE` 可设为 codex.exe 绝对路径；未配置且 PATH 不包含 codex 时，会自动发现 Windows 桌面版安装目录中的 CLI；`LLM_TIMEOUT` 默认 120 秒，DeepSeek 适配器单次请求最多等待 60 秒。

本地 CLI 仍需要联网调用模型，并不意味着模型权重在本机运行。CLI 只返回决策 JSON，工具请求由 Python 执行；它不会自行操作订单。适配器使用只读沙箱、stdin 传递消息、临时 JSON schema、临时结果文件，并禁用 shell、浏览器和插件。每次请求独立，历史由 CarePilot 的消息/记忆传入。

适配器忽略个人 Codex 配置以避免加载个人工具；认证仍使用本机已有 Codex 登录，不复制认证文件。Codex 不提供费用账单，页面显示“费用未计量”，不套用其他模型价格。正文在结构化输出解析完成后发送，不宣称逐 token 实时输出。

离线验证必须显式选择：

```powershell
$env:CAREPILOT_OFFLINE='1'
python -m app.ui.cli --offline --once '订单 TB2026102200101 签收两天了，能退吗？'
python -m pytest
python -m evals.run --mock
```

在线评测：取消 `CAREPILOT_OFFLINE=1` 后运行 `python -m evals.run`；`--judge` 也使用 Codex。离线通过不代表真实模型效果。

## 通用规则直接进入提示词

启动时加载 data/policies 下全部 Markdown 原文，组成每轮售后 system prompt。模型第一次调用就能看到完整规则，后续工具循环也保留全文，不搜索、不摘要、不截断。图片、订单信息和用户诉求在同一对话中与这些条款一起处理。

search_policy 已从工具注册表和提示词移除。引用校验允许完整规则中的实际编号，拒绝不存在的编号。通用政策咨询无需任何工具；订单资格、金额和写入仍由独立校验器及确定性代码约束。特定商品的特殊要求可随订单查询返回，当前没有虚构额外查询接口。

修改规则文件后重启服务即可更新提示词。规则文档与金额/资格代码目前仍须保持一致，不会因为全文进入提示词而自动改写业务代码。

## Codex 启动自检

在项目目录运行 `python -m app.llm.doctor`，会真实调用本机 codex exec，要求返回 CAREPILOT_OK。失败不会回退到 Mock；`--report 文件路径` 可保存诊断结果。提供的启动 PowerShell 脚本会先自检，成功后才启动在线网页。

若 PowerShell 禁止运行 ps1，可在 CMD 中切换到项目目录后直接调用虚拟环境 Python 模块，不需要修改系统执行策略。当前桌面沙箱虽收到 .codex 读写授权，实际进程仍被 Windows 拒绝写入该目录和 installation_id；2026-11-28 已通过普通用户 CMD 完成真实 Codex 自检及在线售后流程验证。普通终端未配置 CLI PATH 的问题由自动发现桌面版 codex.exe 解决。当前沙箱的系统写入限制仍存在，在线服务从普通用户终端启动。

## 图片凭证

每个订单单独一个目录，订单资料和对应图片放在一起，不维护独立图片索引：

```text
data/orders/
  TB2026102200101/
    order.json
    images/
      damage.jpg
      package.png
```

原 16 条订单已拆分为各自的 order.json；原始数据没有真实图片，不虚构图片。可直接把 JPEG/PNG/WebP 放入对应 images 目录，也可通过网页上传。文件名可以自行命名，无需维护凭证 ID，程序内部以文件名关联并校验内容哈希。

只有一条售后流程：用户提供订单号 → query_order 取得订单及关联图片 → 同一售后 LLM 同时接收用户诉求、订单资料、规则/工具结果和原图 → 记录图片判断 → 核验售后资格与金额 → 执行与答复。

网页输入订单号或点击订单，自动显示已关联图片。没有图片时可在“订单图片”入口补充，每个订单最多 4 张 JPEG/PNG/WebP，单张最大 8 MB / 2000 万像素。点击“关联图片并发送售后问题”会保存图片后进入正常聊天接口，不产生独立图片分析会话。原始数据没有商品图片，当前关联的是上传的售后凭证。

接口：
- `POST /api/evidence/upload`：保存图片并关联 user_id、order_id。
- `GET /api/evidence/order/{order_id}?user_id=...`：该身份所属订单的凭证列表。
- `GET /api/evidence/order/{order_id}/{evidence_id}?user_id=...`：读取对应原图。
- 售后统一使用 `POST /api/chat` 或 `/api/chat/stream`；已移除独立的 `/api/evidence/analyze`。

query_order 校验订单归属后返回凭证清单。主流程自动解析本地文件并通过 `codex exec --image` 附图，提供附件序号、订单号与凭证 ID 映射。图片不依赖模型猜测路径，不要求用户手工提供凭证 ID。原图与订单、用户诉求、售后规则处于同一个模型上下文，`assess_damage_images` 仅保存该模型的结构化判断，不再次启动视觉模型。

该工具必须证明原图已传给本次模型调用，判断须覆盖当前全部订单图片；校验文件独立检查分类、依据和局限。模型没看到原图、凭证不属于该订单、遗漏新增图片或返回结构错误，都会失败。有图片却没有有效判断时，资格核验及建单返回 IMAGE_REVIEW_REQUIRED，无法绕过审核直接自动批准。

判断包括可见事实、可能异常外力损伤、合成/编辑迹象、依据、局限及补证建议。没有专用 AI 图片检测器，也不将可疑迹象当作造假定论；人工核实边界继续保留。离线遇到带图片的订单会明确说明未调用视觉模型并转人工，不伪造图片结果。

订单 JSON 和图片保存在同一订单目录，轨迹保存在 runtime。订单上的分析摘要仍是内存状态。新增图片或替换同名图片都会使旧判断失效，必须重新查看全部图片。

## 每个工具允许/失败的条件

所有工具首先校验：参数必须为对象、必填字段、字段类型、枚举、未知字段、当前用户。涉及订单还校验当前身份是否拥有订单。这里的 user_id 是本地演示身份选择，不是生产认证。

| 工具 | 允许调用 | 明确失败或业务拒绝 |
| --- | --- | --- |
| query_order | 有效身份、所属订单、有效订单数据 | 身份缺失、订单不存在/非本人、金额/日期/商品数据异常 |
| query_logistics | 同上，物流事件时间有效 | 同上或轨迹时间格式异常；暂无轨迹是正常查询结果 |
| check_after_sale_eligibility | 所属订单、有效售后类型、非空原因 | 参数/数据异常；不满足规则返回 ok=true、eligible=false |
| create_after_sale_ticket | 明确提交意图、重新核验通过 | CONFIRMATION_REQUIRED、NOT_ELIGIBLE、不同类型在途工单冲突；同类型重复返回原工单 |
| transfer_to_human | 有效身份、非空原因和摘要；订单号可为空 | 非本人订单、无效摘要；校验优先级和等待时间 |
| assess_damage_images | 所属订单，当前全部原图已送入本次售后 LLM，判断格式有效 | IMAGES_NOT_PRESENTED、EVIDENCE_MISMATCH、INVALID_IMAGE_ANALYSIS；不另调模型 |

校验文件不执行订单写入；工具文件不负责决定是否有权绕过校验。注册新工具必须同时注册校验器。写入前后在同一锁内执行，执行异常或结果校验失败恢复原订单，避免失败后留下错误状态。

金额较大、高风险或需要照片等凭证的申请进入 pending_human；目前没有完整的凭证人工审查状态机，因此需要凭证的请求不会自动批准。图片疑点同样只进入人工核实。满减分摊逻辑此次未修改。

## 已知边界

- 订单变化仍在内存；重启会恢复初始订单。会话、订单目录中的图片和轨迹会持久化。重启后历史对话事实不等同于当前订单状态。
- 转人工仍是模拟结果；还没有店长审批后继续执行的完整界面和接口。
- 规则文档和 domain/after_sale.py 是两处独立维护，需要保持一致。
- 页面可以切换演示身份；未实现生产认证、租户隔离和公网部署保护，默认只监听 127.0.0.1。
- 当前 Windows Codex 桌面沙箱里嵌套启动 codex exec 可能在内部 app-server 初始化阶段报 Access denied。此时尚未调用模型。请在用户正常 PowerShell 中运行本项目验证；不要关闭沙箱绕过。项目提供明确错误，不将 Mock 结果冒充真实模型结果。

## 验收样例与本轮验证

完整的正常、异常及图片对照样例见 [测试样例](docs/测试样例.md)。`python -m evals.vision_live --url http://127.0.0.1:8017 --output vision-result.json` 可对运行中的识图版执行 3 张图片的真实模型回归。

自动化测试覆盖原业务、工具前置校验、结果回滚、Codex 子进程协议、图片权限和上传验证。真实 DeepSeek Flash 识图已验证 3 张演示照片：剪断线缆与撬损外壳停止自动退款并转人工；外观完好的对照图未被误判为人为损伤。模拟图片仅用于测试，不代表真实交易凭证。离线评测仅用于规则回归。
