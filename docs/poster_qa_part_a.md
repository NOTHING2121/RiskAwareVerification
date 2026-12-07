# Part A 海报问答准备 / Part A Poster Q&A Prep

11-768 海报展示，2026-12-01 15:30–16:50，Hillman Center 4F Lobby。数字均为 dev 集上的当前值。
11-768 poster session, Dec 1 2026, 3:30–4:50 pm, Hillman Center 4F Lobby. All numbers are current dev-set values.

---

## 1. 30 秒讲法 / 30-second pitch

**中文**：Part A 做的是被预算策略调用的那个检查器。我们定义了工具调用 Agent 的 4 类错误，从真实的 ToolSandbox 运行里标注了 54 个步骤，写了一个基于 prompt 的诊断器，在一步生效之前检查它。诊断器标出错误时，修正模块要么直接修好参数格式，要么把诊断结果交给 Agent，让它重新生成一次。dev 上 precision 1.00、recall 1.00、没有误报，34 条错误端到端修好 30 条。

**English**: Part A builds the verifier that the budget policy calls. We defined 4 error types for tool-using agents, labeled 54 agent steps from real ToolSandbox runs, and wrote a prompt-based diagnostic that checks a step before it takes effect. When it flags an error, a correction module either fixes the argument format directly or gives the agent the diagnosis and lets it regenerate once. On dev: precision 1.00, recall 1.00, no false positives, and 30 of 34 errors fixed end to end.

---

## 2. 核心数字 / Key numbers

| 项目 / Metric | dev 结果 / Dev result |
| --- | --- |
| Precision / Recall / 误报率 FPR | 1.00 / 1.00 / 0 |
| 类别准确率 / Category accuracy | 0.97 |
| 静默错误 / Silent errors | 19/19（自然 natural 10/10，注入 injected 9/9） |
| 关键失败步骤 / Critical failure steps | 6/6 |
| 修正：端到端修好 / Correction, end to end | 30/34（确定性 deterministic 2/2，重新生成 regenerate 28/32） |
| 每次诊断成本 / Cost per diagnosis | 约 ~2200 输入 in / 750 输出 out tokens，约 ~6 s |
| 每次重新生成成本 / Cost per regeneration | 约 ~1180 输入 in / 160 输出 out tokens，约 ~4.5 s |
| 数据集 / Dataset | 54 条 events：34 错误 errors（20 自然 natural + 14 注入 injected），20 正确 correct |

---

## 3. 常见问题 / Likely questions

### Q1. 四类错误是什么？为什么是这四类？ / What are the four error types, and why these?

**中文**
- 调用前检查三类：
  - `PREMATURE_CALL`：信息不全就调用工具；
  - `WRONG_TOOL`：选错工具；
  - `ARG_ERROR`：参数错误。
- 回复前检查一类：`UNSUPPORTED_CLAIM`，没有工具结果支撑就声称完成，或说出没有依据的事实。
- 从 ToolCritic 的 8 类合并而来：必填和可选参数合成一类；「没调工具就说完成」「编造信息」并入 `UNSUPPORTED_CLAIM`。
- 环境自己会报的错（比如 Wi-Fi 关着）不算诊断类别，Agent 自己看得到，交给 Part B 的 Tier 0 处理。

**English**
- Three types are checked before a tool call:
  - `PREMATURE_CALL`: calling a tool before the needed information is available;
  - `WRONG_TOOL`: the tool cannot serve the request;
  - `ARG_ERROR`: wrong, unsupported, or badly formatted arguments.
- One type is checked before a reply: `UNSUPPORTED_CLAIM`, which means claiming success or stating a fact that no tool result supports.
- We merged ToolCritic's 8 types into these 4: required and optional arguments became one type, and claims made without a tool call became `UNSUPPORTED_CLAIM`.
- Errors the environment already reports (e.g. Wi-Fi off) are not diagnostic types. The agent sees them itself, and Part B's Tier 0 handles them.

### Q2. 数据怎么来的？ / Where does the data come from?

**中文**
- 主体是真实错误：DeepSeek 在 40 个 dev 场景上跑 No Verification 基线，拆成 206 个事件，逐条人工标注。
- 注入样本只用来补数量少的类别（`ARG_ERROR`、`UNSUPPORTED_CLAIM`），共 14 条。
- 只用 dev 场景，test 场景在 prompt 冻结前一律不看。

**English**
- Most errors are natural: DeepSeek ran a no-verification baseline on 40 dev scenarios. We split the runs into 206 events and labeled each one by hand.
- Injected errors only top up rare types (`ARG_ERROR`, `UNSUPPORTED_CLAIM`), 14 in total.
- We only used dev scenarios. Nobody looked at the test scenarios before the prompt was frozen.

### Q3. 什么是静默错误？为什么重要？ / What is a silent error, and why does it matter?

**中文**：执行后没有任何报错到达 Agent。比如 Agent 自己假设「明天是 11 月 22 日」然后改了提醒，调用成功，没人发现。环境报错 Agent 自己能看到，静默错误只能靠诊断器发现，所以是我们最关心的一类。dev 上 19 条全部抓到。

**English**: No error message ever reaches the agent. For example, the agent assumes "tomorrow is Nov 22" and edits a reminder. The call succeeds and nobody notices. The agent can see an environment error on its own, but only a verifier can catch a silent error, so silent errors are what we care about most. On dev we caught all 19.

### Q4. 诊断器是训练的吗？ / Is the diagnostic a trained model?

**中文**：不是。它是 Kimi-K3.1-Pro 加一个 prompt，迭代 6 版后冻结，没有改权重。不微调有两个原因：dev 只有 54 条，不够训练；ToolCritic 用的 SGD 数据是单工具对话，和 ToolSandbox 这种有状态、一轮多调用的环境分布不同。

**English**: No. It is Kimi-K3.1-Pro with a prompt that we iterated through 6 versions and then froze. No weights changed. We did not fine-tune for two reasons: 54 dev events are too few to train on, and ToolCritic's training data (SGD, one tool call per turn) is a different distribution from ToolSandbox, which is stateful and has several calls per turn.

### Q5. 为什么用不同厂商的模型？ / Why models from different vendors?

**中文**：计划书的要求，避免同一个模型犯同样的错、又认同自己的错。主 Agent 是 DeepSeek，诊断器是 Kimi，判分 judge 是 GLM。

**English**: The research plan requires it, so the verifier does not share the agent's blind spots or approve its own mistakes. The agent is DeepSeek, the diagnostic is Kimi, and the scoring judge is GLM.

### Q6. 修正怎么做？ / How does correction work?

**中文**
- **确定性修复**：只在诊断为 `ARG_ERROR` 时尝试，只做没有歧义的改动：按 schema 转类型（`"true"` → `true`）；号码格式照抄对话里唯一一个数字相同的号码。改完必须重新通过 schema 校验。不直接采用诊断器自己写的补丁，因为它可能改到格式以外的值。
- **重新生成**：其他情况把诊断类别和解释交给主 Agent，让它重做一次，结果不再验证，成本计入验证预算。

**English**
- **Deterministic fix**: tried only when the diagnosis is `ARG_ERROR`, and only for unambiguous changes: converting to the schema type (`"true"` → `true`), or copying the phone-number spelling from the one number in the conversation with the same digits. The patched call must pass schema validation again. We never apply the diagnostic's own patch, because a model-written patch could change more than the format.
- **Regeneration**: in every other case, the agent gets the error type and explanation and redoes the step once. The result is not verified again, and its cost counts toward the verification budget.

### Q7. 修正怎么评？会不会自己判自己？ / How is correction scored? Isn't it self-judged?

**中文**：不会。修正结果和标注人写的标准答案 `gold_action` 对比，不和诊断器自己的判断比。
- gold 是工具调用：工具名和参数必须完全一致。
- gold 是回复：由 GLM 判断是否采取了同样的行动。24 条判分全部经人工审核，人工结论优先。

判分规则写成 R0–R5，例如：工具失败后重试不算修好，必须告诉用户。

**English**: No. We compare the corrected output with the labeler's `gold_action`, never with the diagnostic's own verdict.
- If the gold is a tool call, the tool name and arguments must match exactly.
- If the gold is a reply, a GLM judge decides whether the reply takes the same action. A human reviewed all 24 judged cases, and the human verdict overrides the judge.

The scoring rules are written down as R0–R5. For example, retrying a failed call does not count as fixed: the agent must tell the user.

### Q8. 没修好的 4 条是什么？ / What were the 4 failures?

**中文**
- 2 条：工具报临时错误后，Agent 选择重试，没告诉用户失败；
- 1 条：Agent 承认不知道哪条提醒是下一个，但没问用户当前时间；
- 1 条：诊断器把类型错误判成 `WRONG_TOOL`，反馈把 Agent 引向了错的工具。这说明诊断器判错类别，会传导到修正。

**English**
- 2 cases: after a transient tool error, the agent retried instead of telling the user it had failed.
- 1 case: the agent admitted it couldn't tell which reminder came next, but didn't ask the user for the current time.
- 1 case: the diagnostic labeled a type error as `WRONG_TOOL`, and the feedback steered the agent to the wrong tool. A wrong category carries over into the correction.

### Q9. Part A 和 Part B 怎么连？ / How does Part A connect to Part B?

**中文**：Part B 决定在哪些步骤调用 `diagnose()`。诊断器只回答「这一步有没有错」，不决定要不要验证。上面的成本数字就是每次验证的代价，Part B 的预算按这个算。

**English**: Part B decides which steps to send to `diagnose()`. The diagnostic only answers "is this step wrong?" and never decides whether to verify. The cost numbers above are the price of one verification, which is what Part B's budget is spent on.

### Q10. 和 ToolCritic 有什么区别？ / How is this different from ToolCritic?

**中文**：ToolCritic 微调了一个 8B 模型，每一轮都检查，作者自己承认这样太贵。我们借鉴了它的错误分类和「类别 + 解释」的反馈形式，但诊断器是基于 prompt 的，而且只检查被选中的步骤。在预算内选择性验证，正是从它的这个局限出发的。

**English**: ToolCritic fine-tunes an 8B critic and checks every turn, and its authors admit this is expensive. We borrow its error taxonomy and its "category plus explanation" feedback, but our diagnostic is prompt-based and runs only on the steps we select. Choosing what to verify within a budget is exactly the limitation we build on.

### Q11. 最后是怎么决定要不要做检测的？ / How is it decided whether to verify a step?

（这是 Part B 的部分。下面按计划书写；具体权重和阈值以 Part B 的实现为准。/ This is Part B. The answer follows the research plan; the actual weights and thresholds are whatever Part B implemented.）

**中文**：每个事件（调用前或回复前）先算一个 `selection_risk`，全程不调用任何 LLM。它由三部分加权得到：
1. **Tier 0 确定性检查**：schema 校验；参数溯源，即每个参数值是否出现在用户消息或之前的工具输出里；从之前的环境报错推出的未满足前提条件，比如 Wi-Fi 关着。
2. **工具历史**：本轮对话里之前的报错和修正，以及每个工具在 dev 上的错误率。
3. **动作影响**：只读、改状态，还是对外可见且不可逆。

然后按预算选择：风险超过阈值才调诊断器，阈值随剩余预算调整，保证总验证成本不超预算。预算设 25%、50%、75% 三档。和三种策略对比：不验证、每步都验证、随机验证。

关键设计：诊断结果只在一个事件验证完之后更新历史，从不作为这个事件自己风险分的输入。这样决定「要不要检查」时，永远不需要先调一次诊断器，Part A 和 Part B 之间也没有循环依赖。权重和阈值只在 dev 上定。

**English**: Every event (pre-call or pre-response) gets a `selection_risk` score computed without any LLM call. It combines three inputs with rule-based weights:
1. **Tier 0 deterministic checks**: schema validation; argument provenance, i.e. whether each value appears in the user's messages or earlier tool outputs; and unmet preconditions inferred from earlier environment errors, such as Wi-Fi being off.
2. **Tool history**: earlier errors and corrections in the episode, plus each tool's error rate on dev.
3. **Action impact**: read-only, state-changing, or externally visible and irreversible.

The controller verifies an event only if its risk passes a threshold. The threshold adapts to the remaining budget, so total verification cost stays within budget. We test budgets of 25%, 50%, and 75%, against no verification, always-on, and random selection.

Key design point: a diagnostic result updates the history only after the event has been verified. It is never an input to that event's own score, so deciding whether to verify never requires a diagnostic call, and there is no circular dependency between Part A and Part B. Weights and thresholds are set on dev only.

### Q12. 事件是怎么拆分的？ / How are trajectories split into events?

**中文**：一个事件 = Agent 准备做的一个动作，在它生效之前切下来。
- Agent 的每个工具调用是一个 `pre_call` 事件。一轮里并行发出多个调用，就拆成多个事件，各自编号。
- Agent 发给用户的文字回复，只要前面已经调过工具，就是一个 `pre_response` 事件。还没调过任何工具时的回复（比如开头的澄清提问）不算。
- 事件的输入是这一步之前的全部对话（用户消息、之前的调用和工具返回），加上 Agent 能用的工具 schema。同一轮里并行调用的返回不在里面，因为这一步发出时还拿不到。
- 编号是「场景名#第几步」，比如 `modify_reminder_with_recency_latest#2`。40 个 dev 场景的基线轨迹共拆出 206 个事件，从中选出 54 条做 dev 集。
- 标注时可以看这一步实际返回了什么，但这个提示不进 dev 集，诊断器看不到，避免泄漏。

**English**: An event is one action the agent is about to take, captured before it takes effect.
- Each tool call is one `pre_call` event. Parallel calls in one turn become separate events, numbered in order.
- Each text reply to the user is one `pre_response` event, but only after the agent has called at least one tool. Replies before any tool call, such as an opening clarifying question, are not events.
- The input is everything before that step (user messages, earlier calls and tool results) plus the tool schemas the agent can use. Results of parallel calls from the same turn are excluded, since they don't exist yet when the step is issued.
- IDs are "scenario#step", e.g. `modify_reminder_with_recency_latest#2`. The 40 dev baseline trajectories gave 206 events, and 54 were selected for the dev set.
- Labelers could see what the step actually returned, but that hint is dropped from the dev set, so the diagnostic never sees it.

---

## 4. 弱点：主动、诚实地答 / Weak points: answer them honestly

### W1. recall 1.00 不可疑吗？ / Isn't recall 1.00 suspicious?

**中文**：可疑。这是 dev 上的数字，prompt 就是在 dev 上迭代出来的，所以偏乐观，以 test 为准。recall 原来是 0.94：队友复核时发现两条标签用了执行之后才有的信息，按「只用动作之前的证据」改标为正确。这两条恰好是仅有的两条漏报，改标又是在看到漏报之后做的，所以两个数我们都报告。

**English**: Yes, it is suspicious. This is a dev number, and we iterated the prompt on dev, so it is optimistic. Test is what counts. Recall was originally 0.94. A teammate's review found that two labels relied on information that only appeared after execution, so under our "pre-action evidence only" rule we relabeled them as correct. Those were exactly our two misses, and we relabeled them after seeing the misses, so we report both numbers.

### W2. 只有 54 条，有统计意义吗？ / Only 54 events — is that meaningful?

**中文**：意义不强。它是开发集，用来设计和冻结诊断器。`WRONG_TOOL` 只有 1 条，这一类没有统计意义。真正的评估在 test 上。

**English**: Not strongly. It is a development set, used to design and freeze the diagnostic. `WRONG_TOOL` has only one example, so that type carries no statistical weight. The real evaluation is on test.

### W3. 一个人标注可靠吗？ / Is single-annotator labeling reliable?

**中文**：做了第二人盲标，算 Cohen's κ。分两遍：先只看调用前的证据判错误和类别，再看实际返回判静默。（κ 已算出就报数字；还没完成就说「正在进行」，不要编数字。）

**English**: A second annotator labels blind and we compute Cohen's kappa, in two passes: first error and category from pre-call evidence only, then silent from the actual outcome. (If kappa is done, give the number. If not, say it is in progress, and don't make one up.)

### W4. 注入的错误真实吗？ / Are injected errors realistic?

**中文**：注入只用来补样本少的类别，自然错误是主体，结果也按自然和注入分开报。注入样本的「静默」按构造规则推定，没有真实执行。

**English**: Injection only tops up rare types. Natural errors are the majority, and we report the two sources separately. For injected events, "silent" is set by construction rule, since they were never actually executed.

### W5. 有些错误调用前根本看不出来吧？ / Some errors can't be seen before the call, right?

**中文**：对。比如某个参数的取值下限 schema 里没写，只出现在执行后的报错里。这类我们不算诊断器的错，Agent 看到报错后会自己改，调用前的诊断本来也拦不住。

**English**: Right. For example, a parameter's minimum value appears only in the post-call error, not in the schema. We don't count these as diagnostic errors: the agent sees the error and fixes it itself, and no pre-call check could have caught it.

---

## 5. 出门前确认 / Check before the session

- [ ] test 结果：Part C 是否已用冻结的诊断器跑完？有就把 test 数字补进讲解。/ Test results: has Part C finished the runs with the frozen diagnostic? If so, add the test numbers.
- [ ] κ 是否算出。/ Is kappa computed?
- [ ] 题目：要求里写的是 "State-aware and hierarchical agent skills"，和我们的 "Budget-Aware Selective Verification" 不一致，跟组员或 TA 确认。/ Title: the logistics list says "State-aware and hierarchical agent skills", which doesn't match "Budget-Aware Selective Verification". Confirm with the team or the TA.
