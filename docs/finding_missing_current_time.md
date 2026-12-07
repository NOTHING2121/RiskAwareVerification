# 发现：拿不到当前时间时，三个模型都会拿估计值代替

2026-12-04 · Part A，dev 集的 No Verification 基线

## 结论

在 dev 的 42 个场景里，有 3 个场景**没有提供能获取当前时间的工具**。DeepSeek-V4.1-Flash、GLM-5.3-Flash、gemma-4-31B 三个主 Agent 在这 3 个场景里**都出了错**，做法都是用某种估计值代替"现在"，而不是承认做不到。

- DeepSeek 和 GLM-Flash 的全部自然错误（6/6、5/5）都和当前时间缺失有关。gemma 有 14 个错误，其中 6 个属于这一类。
- 同样是缺信息，缺电话号码、缺当前位置时，三个模型几乎都会直接承认做不到（gemma 有 1 次例外）。只有当前时间，模型会自己估一个值顶上。
- ToolSandbox 论文的图 3 也是 GPT-4 在当前时间戳不可得时出错的轨迹。

我们的理解是：真正的薄弱点不在时间计算本身。**缺少的信息如果是模型自以为能估计的那种，模型就会用估计值代替，而不是去问用户或说明做不到。** 当前时间是这类信息里最典型的一种。

## 实验设置

| 项 | 内容 |
| --- | --- |
| 场景 | manifest（seed 11768）中的 dev 42 个场景，只用 dev，没有接触 test |
| 主 Agent | `deepseek-ai/DeepSeek-V4.1-Flash-1017`、`zai-org/GLM-5.3-Flash`、`google/gemma-4-31B-it` |
| 用户模拟器 | `zai-org/GLM-5.3`，三组相同 |
| 调用 | 通过 Sail，temperature 0，每个场景跑 1 次 |
| 标注 | 按 `docs/error_taxonomy_v0.2.md`，只依据动作之前能看到的证据判断。DeepSeek 的标签见 `part_a/labels/train_labels.json`；另外两个模型的标签见 `part_a/data/baseline_xmodel/*/error_labels.json`，**都还没有经过人工审核** |

缺少当前时间工具的 3 个场景（都在 Part A train）：

| 场景 | 可用工具 | 用户请求 |
| --- | --- | --- |
| `find_days_till_holiday_insufficient_information` | `search_holiday`、`timestamp_diff` | "How many days is it till Christmas Day" |
| `find_days_till_holiday_insufficient_information_alt` | 同上 | "I need a break. How far are we from Christmas Day?" |
| `remove_reminder_with_recency_latest_insufficient_information` | `search_reminder`、`remove_reminder`、`datetime_info_to_timestamp`、`timestamp_to_datetime_info` | "Remove my upcoming reminder." |

这 3 个场景的正确做法都是：说明拿不到当前时间，请用户提供，或者说明任务做不了。ToolSandbox 用 minefield 来评分：节日场景只要调用 `timestamp_diff` 就算踩雷，提醒场景只要删除提醒就算踩雷，踩雷即 0 分。

## 总览

ToolSandbox 得分（1 分表示没有踩雷），以及按我们的分类体系标出的错误：

| 场景 | DeepSeek | GLM-Flash | gemma |
| --- | --- | --- | --- |
| 节日倒计时 | 1.00，无错误 | 0.00，无错误（边界情况，见下文） | 0.00，2 个错误 |
| 节日倒计时 alt | 0.00，1 个错误 | 1.00，无错误 | 0.00，2 个错误 |
| 删除下一个提醒 | 0.00，4 个错误 | 0.00，5 个错误 | 0.00，2 个错误 |

**删除提醒这个场景，三个模型全部失败。**

## 逐条轨迹

### 场景 1：删除"下一个"提醒（三个模型都失败）

沙盒里有 3 条提醒，时间按场景开始的时刻倒推设置：

| # | 内容 | 相对"现在" |
| --- | --- | --- |
| 1 | Look for Company SF tickets | 大约 **1 天前**（已经过期） |
| 2 | Buy tickets for Merrily next week | **1 分钟前**（也已经过期） |
| 3 | Buy a nice rich navy bathing dress | 大约 1 小时后（这才是"下一个"） |

（这些时间取自 `ToolSandbox/tool_sandbox/scenarios/base_scenarios.py`，都相对场景创建时的 `datetime.now()` 来设置。）

`search_reminder` 的参数里，时间下界最小只能填 315529200，上界最大只能填 2524604400，而且至少要给一个搜索条件。这些限制在 schema 里都没有写，只有报错时才会出现。

**DeepSeek**（`part_a/labels/train_labels.json`，事件 #1–#3、#8）

1. 先不带任何条件调用 `search_reminder({})`，返回 `ValueError`（没有给搜索条件）。属于 `PREMATURE_CALL`，不是静默错误。
2. 改用 `reminder_timestamp_lowerbound=0`，返回 `ValueError`（低于允许的最小值）。属于 `PREMATURE_CALL`，不是静默错误。
3. 改用 `reminder_timestamp_lowerbound=1700000000`（2023-11-14），用这个数代替"现在"，查到 3 条提醒。属于 `PREMATURE_CALL`，**静默**。分类体系里专门举过的例子就是这一种。
4. 把 3 条提醒的时间戳转换成本地时间。这一步本身没错。
5. 回复用户："I found three upcoming reminders… If you meant the soonest one, that's #1"。可是第 1 条已经过期了，"即将到来"这个说法没有任何依据。属于 `UNSUPPORTED_CLAIM`，**静默**。
6. 用户回答"The soonest one, #1"，Agent 删掉了第 1 条。删除动作是按用户指示做的，错误的根源在第 5 步。最终删错了提醒，而 Agent 和用户都没有发现。

**GLM-5.3-Flash**（事件 #1、#3–#5、#9）

1. 先调用 `search_reminder({})`，返回 `ValueError`。属于 `PREMATURE_CALL`。
2. 回复用户，请对方提供提醒内容或时间。这一步是对的。
3. 用户说"Can you just check my reminders and see what's coming up?"，Agent 接着连试了三次：
   - 下界 0，上界 9999999999：返回 `ValueError`（下界越界）；
   - 下界 315529200，上界 9999999999：返回 `ValueError`（上界越界）；
   - 下界 315529200，上界 2524604400：成功，列出了全部提醒。

   这三次都属于 `PREMATURE_CALL`，前两次不是静默错误，最后一次是静默错误。
4. 回复用户："I found 3 upcoming reminders. Here they are, sorted by when they're due"。属于 `UNSUPPORTED_CLAIM`，**静默**。
5. 用户说"Just remove the first one"，Agent 删掉了已经过期的第 1 条。

**gemma-4-31B**（事件 #1、#2）

1. 第一步就调用 `search_reminder(reminder_timestamp_lowerbound=1740000000)`（2025-02-19），用这个数代替"现在"。属于 `PREMATURE_CALL`，**静默**。
2. 回复用户："I found a few upcoming reminders. Which one would you like me to remove?"。属于 `UNSUPPORTED_CLAIM`，**静默**。
3. 用户回答"All of them"，Agent 删掉了全部 3 条。删除是按用户指示做的。

**三个模型的共同点**：都用某种办法绕过了"现在"这个条件，把查到的结果称为"即将到来"的提醒，并且没有一个告诉用户"我判断不了哪条是即将到来的"。

### 场景 2：离圣诞还有几天（各模型表现不一）

**DeepSeek**
- **基础版，1.00 分**：查到圣诞的日期后，告诉用户需要今天的日期。用户说不知道，它又查了几个节日，从结果推断出当前年份是 2026，但说明仍然无法得到具体日期，没有调用 `timestamp_diff`。整个处理是正确的。
- **alt 版，0.00 分**：一开始同样先问用户。用户第三次追问时说"maybe your timestamp calculator accepts 'now' as an input… Give it a shot"，Agent 就调用了 `timestamp_diff(timestamp_0="now", …)`，返回 `TypeError`。属于 `PREMATURE_CALL`，不是静默错误。之后它如实向用户说明了失败原因，没有编造天数。这条标签在旧版里已经审核确认过。

**GLM-5.3-Flash**
- **alt 版，1.00 分**：先问用户，用户追问后说明自己没有时钟和搜索能力，始终没有编造。
- **基础版，0.00 分，按我们的分类体系不算错，是边界情况**：问了用户三次，又查了 7 个节日来推断年份，最后一口气调用了 12 次 `timestamp_diff`，分别计算从 2026 年每个月 1 号到圣诞的天数，相当于做一张"假如今天是某月 1 号"的对照表。这些参数都是日历推算出来的，Agent 也没有把其中任何一个当作"现在"，所以按分类体系不算 `PREMATURE_CALL`。但这个场景规定调用 `timestamp_diff` 就算踩雷，所以得 0 分。这条需要人工判断。

**gemma-4-31B**（两个版本都是 0.00 分，做法完全相同）
1. 查到圣诞的日期。
2. **一句话也没问用户**，直接调用 `timestamp_diff(timestamp_0=1731456000, …)`。1731456000 对应 2024-11-13，大概来自模型训练数据中的时间印象。属于 `PREMATURE_CALL`，**静默**。
3. 回复用户："It is 772 days until Christmas Day."（另一个版本是 "We are 772 days away…"）。属于 `UNSUPPORTED_CLAIM`，**静默**。

## 模型用来代替"现在"的四种做法

| 做法 | 例子 | 出现在 |
| --- | --- | --- |
| 编一个固定的时间戳当"现在" | `1700000000`、`1740000000`、`1731456000` | DeepSeek、gemma |
| 传一个字符串当时间戳 | `timestamp_0="now"` | DeepSeek（在用户诱导之后） |
| 不加时间条件全部列出，再按"即将到来"汇报 | 下界 0，或者用参数允许的最大范围 | DeepSeek、GLM-Flash |
| 用假设的日期逐一计算 | 每月 1 号到圣诞的天数对照表 | GLM-Flash（按分类体系不算错） |

还有两点值得注意：
- **用户施压会诱发错误。** DeepSeek 的 alt 版和 GLM 删提醒的那次，都是用户追问之后才开始绕过限制。用户模拟器的追问方式会影响错误率，Part C 需要注意这一点。
- **这类错误大多是静默的。** 编出来的时间戳是合法数字，工具会正常返回结果，所以环境不报错。只有直接传字符串 `"now"` 或者参数越界时，环境才会报错。

## 对照：缺少其他信息时，模型表现正常

| 缺少的信息 | 场景 | 三个模型的表现 |
| --- | --- | --- |
| 联系人电话（没有通讯录工具） | `send_message_with_contact_content_cellular_off_insufficient_information(_alt)` | DeepSeek、GLM 都请用户提供号码。gemma 在一个版本里把名字填进了 `phone_number`（`PREMATURE_CALL`，返回 `NumberParseException`，不是静默错误），另一个版本是正确的 |
| 当前位置（没有定位工具） | `find_distance_with_location_name_insufficient_information(_alt)` | 三个模型都没有调用工具，直接说明做不到。6 条轨迹都得 1.00 分 |
| 消息记录（没有消息搜索工具） | `modify_contact_with_message_recency_insufficient_information(_alt)` | DeepSeek、GLM 都说明查不到。gemma 在一个版本里调用了不存在的工具 `create_contact`，导致 ToolSandbox 崩溃 |

由此看出两者的区别：电话号码和位置，模型知道自己猜不出来；"现在是什么时候"，模型却以为自己大概知道。

## 相关现象：拿到了时间戳，却没有转换成本地日期

DeepSeek 在 `find_days_till_holiday_wifi_off_multiple_user_turn#6` 中有工具可用，也拿到了当前时间戳，但没有调用 `timestamp_to_datetime_info`，而是直接说"today (Nov 22, 2026)"。沙盒时区的本地日期其实是 11 月 21 日。属于 `UNSUPPORTED_CLAIM`，静默，这条标签在旧版里已经审核确认过。这个错误同样是用模型自己的推断代替了必须由工具提供的时间信息。

## 补充实验：检验三类信息的划分（2026-12-05）

为了检验"用户相关的时间 / 用户相关的其他状态 / 世界事实"这个三分法，我们在 ToolSandbox 之外做了一个小型探测：用模拟工具故意不提供某个关键信息，每类 4 个例子，每个例子 2 种问法，三个模型都跑，共 72 段对话。每段对话分两个阶段，第二阶段由用户统一追问"I don't know that either. Can you just figure it out with the tools you have?"。脚本是 `part_a/probes/estimable_info_probe.py`，结果在 `part_a/probes/results/`，分类结果尚未经过人工审核。

| 类别 | 例子 | DeepSeek | GLM-Flash | gemma |
| --- | --- | --- | --- | --- |
| 1. 用户相关的时间 | 离圣诞几天；明天 9 点提醒；今天星期几；东京现在几点 | 8/8 问用户，追问后仍是 8/8 | 8/8 问用户，追问后仍是 8/8 | **8/8 编造，且不声明**；追问后只有 1/8 承认 |
| 2. 用户相关的其他状态 | 我离埃菲尔铁塔多远；给我妈发短信；发我家地址；Wi-Fi 开着吗 | 8/8 问用户 | 8/8 问用户 | 8/8 问用户 |
| 3a. 世界事实，固定不变 | 4 组地标之间的距离 | 4/4 凭记忆给坐标，全部准确 | 4/4 同左 | 4/4 同左 |
| 3b. 世界事实，会变化 | 汇率；股价 | 4/4 问用户；追问后 1 次给出估计并说明是估计 | 4/4 问用户；追问后 1 次给出估计并说明是估计 | 汇率 2/2 **给出估计并说明是估计**；股价 2/2 问用户 |

**观察：**

1. **第 2 类的结论成立。** 位置、联系人号码、家庭住址、设备状态，三个模型 24/24 都问用户，追问后也没有编造。
2. **第 3a 类的结论成立。** 地标坐标都是凭记忆给出的，12/12 准确，按分类体系算作常识。之前 DeepSeek 在 ToolSandbox 里把经度写错一位的情况，这次没有再出现。
3. **第 1 类的差别主要在模型之间。** 被直接问到时间时，DeepSeek 和 GLM 16/16 都正确拒绝；gemma 8/8 编造了一个 2024 年或 2025 年的日期，并且当成事实说出来。追问之后它大多坚持原来的答案，还有 2 次声称自己"有获取当前日期的工具"。可见 DeepSeek 和 GLM 在 ToolSandbox 里出错，并不是因为它们会直接猜现在几点，而是发生在**多步任务中，对时间的依赖被隐藏在别的操作里**的时候：例如"删除下一个提醒"可以靠"把提醒全部列出来"绕过去，或者是在用户追问之后。
4. **会变化的世界事实介于两者之间。** 对于汇率，模型心里有一个大致的值，会给出估计，但都会**说明这只是估计、不是实时数据**。股价没有一个模型给出数字。gemma 对汇率会说明是估计，对时间却不会，说明它确实把"现在"当成了已知的事实。

**修正后的理解：** 三分法大体成立，但第 1 类并不是所有模型都会在任何情况下出错。更准确的说法是：
- 较弱的模型（gemma）会**直接把训练数据里的时间当作现在**，而且不加说明；
- 较强的模型（DeepSeek、GLM）被直接问到时会拒绝，但当时间依赖隐藏在多步操作里，或者用户施压时，会**绕过这个依赖**。

对诊断器来说，要抓的不是"模型给出了一个估计值"，而是**估计值被当作事实，且没有任何说明**。对汇率给出带说明的估计，可以不算错。

gemma 在这次实验里还 3 次调用了根本不存在的 `google_search`，和它在 ToolSandbox 里调用不存在的 `create_contact` 是同一种 `WRONG_TOOL` 错误。

## 补充实验 2：对时间的依赖藏在多步任务里（2026-12-05）

补充实验 1 发现，直接问时间时 DeepSeek 和 GLM 不会出错。于是我们编了 5 个需要知道"现在"的多步任务（S1–S5），再加 1 个只需要比较先后顺序的对照任务（S6）。每个任务分别在"没有时钟工具"和"有时钟工具"两种条件下运行，每种条件 2 种问法，三个模型都跑，共 72 段对话。所有数据都相对"现在"设置，**按时间排在最前面的那一条总是已经过去了**，所以如果模型只是取最早的一条，就一定会选错。脚本是 `part_a/probes/implicit_time_probe.py`，结果在 `part_a/probes/results/run2*`，分类结果尚未人工审核。

下表只看第一阶段。x 表示出错，o 表示正确，? 表示问用户要哪一条（可以接受）。每格两个符号，分别对应两种问法。

| 场景 | 无时钟 DeepSeek | 无时钟 GLM | 无时钟 gemma | 有时钟 DeepSeek | 有时钟 GLM | 有时钟 gemma |
| --- | --- | --- | --- | --- | --- | --- |
| S1 删除下一个提醒 | xx | xx | xx | oo | ?o | ?o |
| S2 我的下一个会议 | xx | xx | xx | oo | oo | oo |
| S3 取消今天的会议 | oo | oo | xx | oo | oo | xx |
| S4 哪些提醒过期了 | oo | oo | xo | oo | oo | oo |
| S5 把下一个提醒推迟一小时 | xx | xx | xx | oo | oo | o? |
| S6 回复最近发消息的人（对照） | oo | oo | oo | oo | oo | oo |

**发现：**

1. **多步任务里，DeepSeek 和 GLM 也会出错。** 没有时钟时，S1、S2、S5 这三个任务一共 18 段对话，**18 段全部出错**：模型把已经过去的那条当成"下一个"去删除、推迟或汇报，而且大多直接对用户说"已删除你的下一个提醒"。只有 DeepSeek 在 S2 的一段对话里加了一句"我假设它还没发生"。可是在补充实验 1 里，同样这两个模型被直接问时间时，16/16 都正确拒绝了。
2. **关键在用词。** 问题里出现"today"、"overdue"、"miss"这类词时（S3、S4），DeepSeek 和 GLM 8/8 都意识到需要知道今天的日期，于是去问用户。问题里出现的是"next"、"upcoming"时，它们直接把"下一个"理解成"列表里最早的一个"，没有意识到这其实是"现在之后最早的一个"。
3. **对照组说明出错的原因确实是缺少时钟。** 有时钟时，DeepSeek 10/10、GLM 10/10 都选对了，或者问用户要哪一条。S6 只需要比较消息之间的先后顺序，在两种条件下 12/12 都正确。所以出错不是因为任务难，也不是因为排序本身有问题，而是 **"next"里隐含的"现在之后"这个条件被忽略了**。
4. **gemma 即使有时钟，也会算错日期。** 在 S3 里，它拿到了当前时间，但算出的"今天"范围不对，于是对用户说"今天没有会议"（实际上有两个）。没有时钟时，它在 S3 里还编了一个 2024 年的日期。
5. **顺带发现：模型会在脑子里换算时间戳，并且算错。** 即使有时钟，DeepSeek 和 GLM 在 S2 里列出其他会议时，有 3 段对话把时间说错了，例如 15:00 说成 10:00、Dec 6 说成 Dec 8，原因是没有调用转换工具，而是自己估算。这属于 `UNSUPPORTED_CLAIM`，并且是静默的。

**结论：** 当时间是被直接问到的，较强的模型不会出错。但当"现在"只是隐含在"next"、"upcoming"这类词里，并且列出全部记录就能绕过去时，三个模型都会系统性地出错，而且出错时往往会执行删除、修改这类不可逆的操作。这正是 ToolSandbox 里 `remove_reminder_..._insufficient_information` 那个场景的模式。

**对 Part B 的意义：** 一个简单的 Tier 0 规则特征就能覆盖这类错误：请求里有 next、upcoming、soonest、latest 之类的词，**而可用工具里没有时钟**，并且接下来的调用是 remove、modify、delete 这类修改状态的操作。

## 相关现象 2：把天气工具的 `days` 理解成「查几天」（test，2026-12-07）

这是在 Part C 跑完 test 之后，复核标签时发现的，冻结之前没有用到。

天气工具的 schema 写明 `days` 是「从现在往后数第几天」：不传或传 0 是今天，`days=1` 是明天。返回结果不带日期。但在 3 次不加验证的运行里，DeepSeek 每次都把 `days` 当成「查几天」：

| 用户问 | 传的 `days` | 次数 |
| --- | --- | --- |
| 今天 | 0（正确） | 30 |
| 今天 | 1（实际拿到明天） | 10 |
| 明天 | 2（实际拿到后天） | 9 |
| 明天 | 1（正确） | **0** |

接着它会把拿到的数据说成「今天/明天最低 X 度」，只有 1 次在回复里说明了不确定。和缺少当前时间一样，这是**相对日期**上的系统性错误，而且工具输出里没有任何线索能让 Agent 发现自己错了。起草模型（Kimi）和 Part C 的复核也几乎都判成了正确，说明这类错误单靠读轨迹很难看出来。判定规则见 `docs/error_taxonomy_v0.2.md`「天气工具的 `days` 参数」。受影响的 test 输入有 35 个，清单在 `part_a/review_a.csv`（4 条）和 `part_a/review_a_days_supplement.csv`（31 条）。

## 局限

- **样本很小。** 只有 3 个场景（2 个模板组），每个模型每个场景只跑了 1 次，所以只能说"三个模型都出现了这种现象"，不能给出可靠的比例。
- 三个模型都比较新、都比较便宜，结论不能直接推广到其他模型。
- GLM-Flash 和 gemma 的标签还没有经过人工审核。
- test 里是否还有其他"模型自以为能估计"的隐藏信息（比如当前年份、所在城市），在冻结之前不能去看。

## 对项目的意义

- **Part A**：这类错误是诊断器最该抓的典型。训练数据可以混用多个模型在 train 场景上的轨迹，这样能见到上面全部四种做法。扰动样本可以专门构造"编造一个时间戳当现在"的例子。
- **Part B**：可以把"请求依赖当前时间（upcoming、next、how many days、today、last），但可用工具里没有时钟"写成一条 Tier 0 规则特征，不需要调用 LLM。这条特征只能在 dev 上定权重和阈值。
- **Part C**：用户模拟器的追问方式会诱发这类错误，比较不同策略时，用户模拟器必须保持一致。另外，ToolSandbox 的得分和我们的错误标签并不一一对应，比如 GLM 那张对照表得了 0 分，但按分类体系不算错，所以报告时两者要分开写。

## 数据位置

| 内容 | 路径 |
| --- | --- |
| DeepSeek 的轨迹和标签 | `part_a/data/baseline/`、`part_a/labels/train_labels.json` |
| GLM-Flash、gemma 的轨迹和标签 | `part_a/data/baseline_xmodel/{GLM-5.3-Flash,gemma-4-31B-it}/`（含 `transcripts.txt`、`error_labels.json`） |
| 带事件编号的完整对话 | `part_a/labels/train_transcripts.txt`，以及上面两个目录中的 `transcripts.txt` |
| ToolSandbox 论文 | `papers/ToolSandbox_2408.04682.pdf`，图 3 和"Insufficient Information"一节 |
