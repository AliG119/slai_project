# SLAI · 电商售后退赔判定与风控智能体

可独立运行的 Python 3.10 项目，配有中文桌面工作台与 CLI。实现「读取订单/买家/店铺规则 → 工具核算 → 分支判断 → 写入模拟订单状态」闭环。默认离线即可运行，不需要 API Key，也不需要安装 pip 依赖。

## 直接启动

当前电脑已验证的解释器：`D:\conda_envs\slai\python.exe`（Python 3.10.22，Tk 8.6）。

**双击 `start.bat`** 即可打开桌面工作台；或在 Anaconda Prompt / 已初始化 conda 的终端运行：

```powershell
conda activate slai
cd E:\slai
python run.py
```

也可不激活环境直接运行：

```powershell
& 'D:\conda_envs\slai\python.exe' 'E:\slai\run.py'
```

项目使用 Python 标准库：Tkinter、SQLite、Decimal、urllib、unittest。不需要重建已有 conda 环境。如复制到另一台机器，可先激活其 Python 3.10 环境，或设置 `SLAI_PYTHON` 为解释器完整路径；`environment.yml` 仅供可选重建。

## 演示路线

1. 选择左侧内置场景，确认订单/商品以及申请表，可修改日期、数量、原因、凭证与退件验收标记。
2. 执行判定，查看结果、核算步骤、引用规则、工具轨迹和处理前后状态。
3. 选择「满减回收」：原单 240 元，满 200 减 30，实付 210 元。退 100 元商品后剩 140 元，不再享受优惠，本次应退 **70.00 元**。
4. 选择「历史风控」，执行后到店长复核页填写说明并审核；再次核验最新余额与退货条件，符合全部条件才模拟退款。
5. 选择「等待补证」，执行后勾选凭证，再提交：演示补证后重新进入判定流程。选择「等待验收」可在确认退件后再次提交。
6. 选择「超7天质量」，查看自动切换质保换新任务状态；该状态不计入已退款金额。
7. 历史记录可查看和导出完整 JSON。需要重演时使用恢复示例功能；它会清空本地模拟历史。

同一次桌面会话中，未修改内容的申请会复用编号，重复点击只取回已有结果。如确实要对下一件商品提交完全相同的申请，使用表单底部的「新建同类申请」并确认。修改凭证、退件状态或其他内容会生成不同申请，资金上限仍由当前订单已退记录约束。

`evidence=true` 是演示中的人工已核验标记，未实现图片识别或凭证真实性鉴定。店长页是本地角色演示，没有生产身份认证。质保换新只创建本地任务状态，不接真实发货或支付。

## 命令行

```powershell
# 查看8条场景及可编辑的请求结构
python run.py --offline list

# 自动运行8条场景并比较预期结果；使用临时数据库，不影响桌面历史
python run.py --offline demo

# 执行单条，写入 runtime/slai.sqlite3；再次使用相同key和输入不会重复退款
python run.py --offline process --scenario coupon --request-id coupon-demo-1 --output runtime/result.json

# 自定义申请：将 list 中任一 request 对象另存为 JSON 并修改
python run.py --offline process --file request.json --request-id custom-001

# 查看历史
python run.py --offline history

# 店长复核：以历史里真实的 CASE-... 替换占位符
python run.py --offline review CASE-REPLACE-ME approve --note "已核对退件与历史记录，风险复核通过"

# 清空历史恢复样例，或替换为自建数据集（均显式确认）
python run.py --offline reset --confirm
python run.py --offline import my_dataset.json --confirm

# 独立数据库用于现场验证；全局参数放在子命令前
python run.py --db runtime/live-demo.sqlite3 --offline process --scenario normal

# 回归测试
python -m unittest discover -s tests -v
```

CLI 返回码：0 成功，1 演示预期不匹配，2 输入/文件错误。所有金额为两位小数字符串；JSON 文件采用 UTF-8。

## 可选大模型工具调用

将 `.env.example` 复制为 `.env`，配置 `SLAI_API_KEY`、`SLAI_BASE_URL` 与 `SLAI_MODEL`，然后重启。仅当 key 和 model 都非空时启用网络模式。服务须支持 Chat Completions 的 `tools` / `tool_calls` 协议；模型由用户根据服务可用能力选择，不固定型号。兼容协议参考 [官方 function calling 文档](https://developers.openai.com/api/docs/guides/function-calling)。

模型可调用 `get_order`、`get_buyer`、`get_policy`、`get_refund_state`、`calculate_refund` 五种工具。它们只访问当前申请的已绑定订单，不接受跨订单参数。程序执行真实工具调用并回传结果，最多8轮、20次工具调用，每次HTTP超时20秒。

大模型输出建议和文字说明；本地规则独立决定金额、资格和状态。模型不能调用状态写入或支付工具。结论不一致、服务失败、非法工具或达到上限时，界面明确显示本地回退，继续按确定性规则处理。模型文字作为未验证的辅助说明展示，不代替结果字段。`.env`、Key 不写入审计记录或提交到仓库。配置远程服务后会向该服务传送本次模拟申请与工具返回的模拟数据。使用 `--offline` 可强制禁止模型调用。

## 规则与状态

业务策略见 [店铺售后与风控规则](docs/STORE_POLICY.md)。可执行阈值和引用条款来自 `data/policy.json`，应与 Markdown 同步修改。更改规则时更新版本号；历史记录包含当时规则快照和版本。规则分支逻辑集中在 `slai/engine.py`，新增规则类型需同步修改代码。

状态包括 `APPROVED`（已执行模拟退款）、`WAITING_RETURN`（等待退件）、`NEED_EVIDENCE`（补证）、`REJECTED`（驳回）、`MANUAL_REVIEW`（转人工）、`WARRANTY_REPLACEMENT`（质保换新任务）。

只有 `APPROVED` 才累加已退金额和商品数量。其他状态显示的核算金额都是预览，不是已付款。SQLite 用单个事务提交判定、订单状态和审计；按请求 ID 幂等，拒绝同一 ID 的不同输入。新请求也会核验已退数量和余额。店长审核追加新事件，保留原始判定；批准只解除历史风控阻挡，不能跳过凭证、退件或资金上限检查。其他人工原因可能仍需修正申请并重提。

申请日期是为了现场验证可编辑的业务输入，固定示例日期为 **2026-11-28**；不随系统时间漂移。系统为比赛演示设计，所有订单和资金都是本地模拟；店铺规则不代表任何平台的现行政策。

## 数据与目录

`data/seed.json` 提供8条模拟订单、8个买家、8条正常/异常场景。导入格式与它一致，顶层为 `orders`、`buyers`、`scenarios` 数组；导入前验证关联、金额和业务字段，失败不会更改现有数据库。导入成功会清空旧历史和订单状态。

- `run.py` / `start.bat` / `start.ps1`：入口和启动脚本。
- `slai/gui.py`：桌面客服工作台、店长审核与审计查看。
- `slai/service.py`：编排、工具调用、幂等、状态更新与复核。
- `slai/engine.py`：确定性业务与 Decimal 核算。
- `slai/store.py`：SQLite事务和数据集验证。
- `slai/llm.py`：可选受限模型工具循环。
- `data/`、`docs/`：可编辑样例、机读规则和说明。
- `tests/`：业务边界、资金约束、状态持久化与模型工具协议测试。
- `runtime/`：自动生成的本地数据库与导出文件。

可通过 `python scripts/package_project.py` 生成 `dist/SLAI-project.zip`。压缩包仅包含源码、规则、说明和测试，不包含 API 配置、模拟数据库或缓存。
