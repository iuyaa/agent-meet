# Meet 操作指南

简体中文 · [English](USAGE.en.md)

[返回首页](../README.md) · [技能操作规约](../SKILL.md) · [审核收尾](../references/finalization.md)

首页提供安装和自然语言示例。本页保留角色配置、续聊及底层命令说明。
所有占位路径均需替换成初始化返回的实际路径。

## 角色和轮次如何设置

可以直接在发起时用自然语言要求，不需要手写配置：

> $agent-meet 讨论 glp-content 的 agent 改造方案，最多 3 轮。
> 由你主持，请产品经理、架构师、开发、用户、业务负责人五个角色参加。
> 默认全部 Claude；架构师使用 Codex。最后给出共识、分歧和待验证问题。

角色的名称、关注点和使用的 CLI 后端独立设置。未指定时全部用 Claude。
想全部使用 Claude，去掉最后的“架构师使用 Codex”即可。分配给 Codex 的额外角色需要
本机配置好 Codex CLI，当前主持人可以继续来自桌面应用。

上面的五角色示例是“主持人 + 指定的 5 个角色”，共 6 个参与者。如果希望原主持人本人兼任架构师，
直接说“你担任架构师并主持，其余 4 个角色参加”。用户角色是模拟使用者视角。

**一轮 = 主持人提出问题 + 每个角色各回复一次**。最多 3 轮、5 个额外角色，
最多产生 18 条普通发言，之后的结论草案和审核另算。首轮各自判断，后续各轮可看到
上一轮所有角色意见，并结合主持人追问交叉讨论。默认最多 3 轮，支持 1–20 轮、1–8 个额外角色。
问题已解决时可提前在完整轮次后总结；明确要求恰好 N 轮时按该要求执行。

轮次和角色在创建讨论时确定，页面显示当前配置与进度。已有的双人讨论继续可读，
开启多角色或换配置请新建讨论。完整命令及重试说明见
[角色讨论说明](../references/role-discussions.md)，五角色模板见 [examples/roles.json](../examples/roles.json)。

![五角色讨论演示，使用模拟 CLI](../examples/group-preview.png)

上图来自模拟 CLI 进程，未调用真实模型。每轮在同一个前台工具执行中并行调用各角色，
返回后仍由原主持人结合长期背景继续判断。草案需每个角色明确审核接受，再由主持人处理最后意见并归档最终结论；
有人反对、超时或无回复都会保留对应状态。

## 限制用完后继续讨论

双人和多角色模式都可以在**原房间**续聊。你可以直接说：

> 再讨论两轮，重点核对失败路径，恢复原来的参与角色会话，不要新建讨论。

或：

> 延长十分钟，继续原讨论。

原主持人保留长对话，各角色恢复原生会话 ID，消息、简报、旧结论和审核都留在原记录里。
旧结论作为历史保留，追加讨论后不会继续被当作当前全体结论；本次结果需重新审核。
v0.6 的已有房间也能原地使用，不用迁移或初始化新房间。

**结论草稿前先评估，不因轮次用完就强行总结。** 主持人记录“可以总结”或“需要继续”、
依据、关键缺口、允许保留的不确定性及下一步。若还需要额外轮次或时间，先说明理由和
建议追加的额度，由你决定；默认不自动追加。你已明确说“再两轮”时不会重复征求确认。
若不追加，则保留并导出实际进展与未解决问题。

```bash
python3 /absolute/path/agent-meet/scripts/chat.py assess --room ROOM --as codex --request-id readiness-1 --file DISCUSSION_DIR/assessment.json
python3 /absolute/path/agent-meet/scripts/chat.py extend --room ROOM --as codex --request-id approved-more-1 --rounds 2 --minutes 10 --reason '用户确认再讨论两轮，核对失败路径'
```

`assess` 结构见 [examples/assessment.json](../examples/assessment.json)。新建前台讨论在没有有效
“可以总结”评估时会拒绝草稿，新发言或审核后需重评。评估由原主持人作出，工具验证记录
和结构，不能替代事实核查。角色会话无法恢复时明确报错，不悄悄新建替代会话。

仅追加轮次但时间已过，会续上 10 分钟；仅延时且轮次也已用完，会加一轮。
如只想延长重新评估和审核的时间，显式指定 `--rounds 0 --minutes 10`。
运行中先等调用结束或停止后再追加。完整规则见 [续聊说明](../references/continuation.md)。

## 上下文压缩或会话恢复失败

先检查失败调用的 stderr、JSON 结果和实际使用的 CLI 版本，区分压缩失败、超时、额度及认证问题。
多角色追加后的首次调用会补齐完整可见历史，之后只发送游标之后的新事件，继续恢复原生会话；
这能减少重复输入，但不会压缩已经积累的原生会话历史。

Claude 支持在原会话内使用 `/compact`；需要根据本机版本和具体错误恢复。
当前版本没有同房间内的原生会话交接命令，用户同意换会话也不能靠清空 ID 或改数据库绕过校验。
应保留讨论记录、其他角色的成功回复和未解决问题。具体日志位置与边界见[故障排查](../references/session-failures.md)。

## 选择主持人与参与者

主持人、角色、后端是三个独立设置：角色是职责，后端是运行这个角色的 agent，
主持人是当前发起讨论的会话。常见请求可以这样写：

> 在当前 Claude 会话使用 agent-meet，请 Codex 评审这个方案，保留当前上下文。
>
> 在当前 pi 会话使用 agent-meet，请产品经理用 Claude、架构师用 Codex、
> 开发用 OpenCode 讨论三轮；你继续主持。

双人初始化显式设置 `--main claude --backend codex` 即可反向调用；
`--main pi --backend opencode` 则由 pi 邀请 OpenCode。`--reviewer` 可另设身份，
`--model` 可指定该 CLI 支持的模型。多角色配置逐项设置 `backend`，无需更换主持人。
旧房间未保存 backend 时继续按 Claude 读取，不改动已有会话。

详见 [调用适配与宿主说明](../references/agent-adapters.md)。下面仍以 Codex 邀请 Claude 为例；
其它宿主应把 `--main` 和所有 `--as` 换成自己的实际身份，并选对 `--backend`。

## 默认流程

1. 当前主持人从已有上下文整理简报：问题、目标、当前判断、约束、已有决策、否决方案、代码依据和未知信息。
2. 工具保存可查看的简报，并把它作为当前主持人的开场消息。
3. 打开本地群聊页面；当前主持人调用 Claude 一次，并保持工具执行等待其返回。
4. Claude 读取简报和相关项目文件，回复观点、依据或疑问。
5. 原主持人结合原有长对话追问、反驳或补充信息；下一次调用恢复同一个 Claude 会话。
6. 原主持人先评估是否可结束；提交草稿后请参与者审核，再逐项处理最后审核意见并保存最终结论，最后导出。需要追加时先说明理由，由你决定。

**简报不是完整历史的自动复制。** 它保存本次讨论需要的背景摘录；原主持人始终负责
结合未写入简报的长期上下文把关。Claude 可指出材料缺失，不应假定自己知道全部历史。
双方同意某份记录也不能代替事实验证。

正常讨论在同一个用户回合内，通过「工具执行 → 返回结果 → 原主持人继续」推进。
无需复制邀请语，也不应要求你再发送「继续」。若宿主工具返回运行中的执行 ID，
主持人应等待同一个执行完成。如果宿主确实结束了整个回合，skill 无法强制唤醒该 UI。

## 工具入口

把上下文写成 UTF-8 JSON；完整结构见 `examples/briefing.json`。
八个字段都必须提供，不知道的列表可以为空，不应编造已有决策。

```bash
python3 /absolute/path/agent-meet/scripts/consult.py init --cwd /absolute/path/project --briefing-file /absolute/path/work/briefing.json --main codex --backend claude
python3 /absolute/path/agent-meet/scripts/view.py start --room ROOM --open
python3 /absolute/path/agent-meet/scripts/consult.py reply --room ROOM --request-id claude-1
```

`ROOM` 表示初始化返回的实际 `room` 路径，不能直接传入这个占位词。
`init` 自动加入双方身份，把简报记录为主参与者的第一条消息，暂不调用模型。
简报保存在 `<ROOM>.consult/briefing.json` 和 `briefing.md`，你可以直接查看。
省略 `--room` 的初始化会在项目 `.agent-meet/` 下新建独立目录。
`reply` 只执行一次 Claude 调用，返回并记录这一轮回复，不运行后台聊天循环。

原主持人判断回复后，如需追问，先写好 UTF-8 消息文件，再执行：

```bash
python3 /absolute/path/agent-meet/scripts/chat.py send --room ROOM --as codex --request-id main-2 --text-file DISCUSSION_DIR/follow-up.txt
python3 /absolute/path/agent-meet/scripts/consult.py reply --room ROOM --request-id claude-2
```

Claude 不在 PATH 时，初始化加 `--cli /absolute/path/to/claude`，传入可执行文件路径。
Windows 可用 `py -3` 替代 `python3`，路径含空格时加引号；原生 Claude 和标准 npm
包装脚本均有适配，旧 CLI 如果不支持相关参数，需要更新。

普通消息交替发送。每个新操作使用新 request-id；成功结果丢失时，原 ID 重试返回
已经保存的回复，不重复调用模型。错误或中断需要先检查日志，再明确使用新 ID 重试。
恢复会话时如果 CLI 返回不同的原生会话 ID，工具报错，不静默新建替代会话。

## 本地群聊页面

![本地讨论页面，使用预先编写的演示消息](../examples/chat-preview.png)

上图是脚本生成的演示记录，没有调用模型。

页面约每秒同步一次，显示真实记录中的完整发言、正在调用或等待哪一方、调用错误、
结论草案、审核结果及依据消息。左侧是消息流，右侧是简报和讨论结果。
模型回复完成并写入记录后才显示，不展示模型私有推理过程。
消息、简报、结论草案和审核意见支持 Markdown：标题、粗体、斜体、删除线、行内代码、
代码块、嵌套列表、任务列表、引用、链接及表格。代码保留缩进；宽代码和表格在内容区域内
横向滚动。HTML 按文字展示，图片显示为可点击链接；导出始终保留原始 Markdown。
每条消息可折叠，长消息默认收起；支持全部展开/全部折叠，刷新及新增消息不会丢失选择。
折叠只影响页面显示，完整记录和导出原文保持可用。

- **停止讨论**：先提示确认，再关闭讨论并取消正在执行的模型调用，已有消息保留。
- **导出记录**：下载 Markdown 快照，包含全部原话、草案及实际审核状态。
- **继续追问**：在原主持人会话输入，保留其已有上下文。

不需要安装 Node、前端依赖或 Golutra。`start` 自动选择本机空闲端口，重复执行复用
已运行的页面；`--open` 尝试打开默认浏览器，也会返回完整本地链接。
链接包含本讨论的访问令牌，应保留 `#` 后内容；前端文件不使用外部 CDN。
服务只监听 `127.0.0.1`，同一台机器上的浏览器可访问。远程环境需要宿主支持的
本地隧道，否则用 CLI 和导出记录；不会自动对公网开放。

Windows 下工具内部启动的页面服务、后台进程和 CLI 均禁止新建控制台窗口；Linux/macOS
不会由这些入口打开终端应用。页面服务会在讨论结束后保留，方便回看，不代表模型仍在调用。
通过宿主的命令工具直接执行 Python 入口，不要再套 `Start-Process`、`cmd /k` 或新终端。
如果遗留窗口属于旧页面服务，升级不会自动替换它；需关闭旧页面服务，再用新版启动。

讨论结束后页面仍可查看。关闭浏览器标签不停止讨论；关闭本地页面服务也不停止讨论：

```bash
python3 /absolute/path/agent-meet/scripts/view.py status --room ROOM
python3 /absolute/path/agent-meet/scripts/view.py close --room ROOM
```

页面不是宿主 UI 的唤醒接口，不能给已经结束的 Codex Desktop 回合注入消息。
正常推进仍使用当前回合中等待的工具返回。页面打开失败不妨碍继续讨论。

## 结论与检查

原主持人使用 `chat.py propose` 提交草案，再用一次 `consult.py reply` 让 Claude 审核。
结论必须引用双方真实消息，可保留分歧和待确认问题。具体命令见 SKILL.md。
审核未通过的草案不会被标为共识；超时、报错、无回复也不算同意。
审核通过后进入“待整理最终结论”，主持人必须处理最后回复中的每项意见，
执行 `chat.py finalize` 后再导出并汇报。详见[审核收尾](../references/finalization.md)。

```bash
python3 /absolute/path/agent-meet/scripts/consult.py status --room ROOM
python3 /absolute/path/agent-meet/scripts/chat.py stop --room ROOM --reason '用户停止'
python3 /absolute/path/agent-meet/scripts/chat.py export --room ROOM --output DISCUSSION_DIR/report.md
```

默认 12 条普通消息（含简报）、10 分钟讨论、2 分钟结论审核、最多四次草案。
讨论中的单次调用默认等待可见进展，连续 180 秒无进展时结束，单次最多等待 600 秒。
CLI 发出的正文、推理或工具进展可以刷新空闲计时。显式传入 `--turn-timeout`（1–600 秒）
会设定单次硬上限。会议的讨论和审核时限照常生效。
停止讨论会让正在执行的调用终止其 CLI。日志、请求缓存及 Claude 原生会话 ID 位于
`<ROOM>.consult/`，运行中调用的状态位于 `<ROOM>.peers/`。
讨论目录应放在版本控制外；工具不会改写项目配置或用户登录信息。

讨论通过各适配器限制项目写入能力，通信写入由 Python 工具处理。pi 禁用扩展及技能；
OpenCode 使用独立讨论 agent 的只读工具权限，2.x 每次调用使用独立服务，避免复用旧配置。
模型调用使用现有 CLI 的模型配置和账户，工具本身不提供模型访问。

## 会中邀请与派工

在发起讨论的原会话告诉主持人要加哪个角色、交给谁、要交付什么。你可以说“请业务负责人入会判断验收条件，再让现有架构师只读检查实现，带代码出处回来”。主持人也能在你授权的范围内根据讨论进展安排这些动作。

- 新角色在当前轮参与，收到会议简报和点名引用的证据。已有参与者保持自己的会话。受托双人讨论会原地切换到多角色流程，房间、查看地址和消息编号继续使用。
- 只读核对和代码审查复用参与者的讨论会话。修改代码和运行测试可交给 Claude Code、Codex CLI 或 Antigravity CLI。实现使用隔离的 Git worktree，执行会话可新建，也可通过 `--session-id` 指定。
- 原房间展示任务、提交结果、检查和审核。主持人可验收、要求返工或取消，核实后的结果可作为会议结论的依据。适用的改动由主持人显式应用。
- 派工不增加讨论轮数。时间或轮次需要追加时，由主持人说明原因并等你决定。已经发出结论草稿的会议须先明确续聊，再邀请或派工。

命令和任务文件示例见 [live-meeting.md](../references/live-meeting.md)。

### 会中查证公开资料

在主持会话里交代“请 Hermes 和 Qoder 讨论这个问题，遇到需要外部证据的地方，用已有的网络工具查公开文档，给出链接再继续”。主持人可以把查证记录成一项只读任务。能查到的来源随结果回到原会议，缺少工具或访问权限时记录证据缺口，继续用手头材料讨论。网络搜索和 SSH 沿用 agent 自己的工具和权限。DSH 的任务级 `--web-search` 选项仍可使用。[查证任务命令](../references/live-meeting.md#verify-public-web-sources)

## 实现、测试与代码审查任务

```text
$agent-meet 请设计解决方案和验收标准，再让 Codex 使用我给的原生会话 UUID 实施。
你负责检查差异和测试。需要返工时继续同一个 Codex 会话。
```

也可以明确要求“只 Review 当前改动，不修改文件”。原主持人提取当前会话里的
背景、约束和验收标准，执行端在隔离 Git worktree 中实现。原项目的已暂存、
未暂存和未忽略的新文件都会复制为任务起点，不更改原项目 HEAD 或索引。

支持 Codex 主持、`agy` 实现，也支持 `agy` 主持、Codex 实现。用
`task.py init --backend codex --session-id CODEX_UUID` 接续已有 Codex 会话。接续
`agy` 时使用 `--backend antigravity --session-id AGY_UUID`。会话可以在 Agent-Meet
外创建，执行端必须能在当前本地配置中恢复它。会中派工使用 `meeting.py assign --session-id`。

阻塞和调用失败会单独记录，已生成的工作副本和原会话会保留。
主持人核对实际 Git 差异、运行检查。页面分别显示执行端的测试说明和主持人实际运行的检查。

验收通过只在隔离分支创建交付提交；“应用”才将改动带回原项目工作区。
应用不会替你暂存、提交或推送原分支。如果原项目在任务涉及的文件上有了新改动，
会拒绝覆盖；无关文件的新改动保留。Git worktree 提供文件副本隔离，**不提供操作系统安全沙箱**。

默认总时间 60 分钟、最多 5 次执行（包括失败尝试），单次调用默认 900 秒。
检查命令默认超时 300 秒。返工继续原会话和原工作副本；额度用完后说明理由，
由用户决定追加。每项任务由一位执行者负责。

需要 Git 2.31+、至少一个提交，以仓库根目录作为项目路径；暂不支持子模块和未解决的合并冲突。
忽略文件、依赖和本地环境文件不自动复制，测试可能需要先安装依赖。
数据仍在 `.agent-meet/本次任务/` 中，数据库旁有 `.task/` 日志和 `.view/`。
Antigravity 工作副本需要时放在源仓库外，可用 `task.py status` 查看路径。
CLI 原生会话还依赖其自己的会话存储，不能只备份数据库。

若失败，任务命令会返回日志目录。查看其中 `turn-001.stderr.txt` 和
`turn-001.result.json`，同时检查实际差异，再显式重试；重复旧失败请求不会自动再次执行。
上下文压缩失败仍需排查 CLI/网关，本功能不会替换原会话来绕过错误。
完整工具命令见 [task workflow](../references/task-workflow.md)。
