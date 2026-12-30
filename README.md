# Codex 原对话修复手册与 Skill

**新对话能用，旧对话一发消息就断流？** 先展开最近一次失败的详细错误。相同的 `stream disconnected` 提示，可能出现在连接服务、重放旧消息、压缩上下文三个不同阶段。找准失败阶段，才能决定该改路由、恢复当前分支，还是处理某条历史记录。

本项目整理了保留原对话的修复案例，提供[可安装的 Skill](#安装) 和[只读诊断脚本](#只读检查)。脚本不会自动切换服务、发起压缩或发送消息。**如果原对话已经能正常回复，停止修复。** 历史日志里仍然能搜到过去的报错。

## 从最新一轮报错选择修复方法

![按行从左到右读取。401 查入口，压缩失败查模型，旧记录查不到时查引用，重发后复发查分支，403 查拒绝原因。](docs/figures/triage.png)

[可编辑 SVG](docs/figures/triage.svg) · [连接与路由](skills/codex-provider-repair/references/routing.md) · [原生压缩步骤](skills/codex-provider-repair/references/compaction.md) · [历史兼容与回退](skills/codex-provider-repair/references/repair-lessons.md)

先用已有记录比较同一时段的新旧对话，核对实际使用的模型、提供方和协议。若新旧对话走的是不同入口，新对话成功只能证明其中一个入口可用。原生压缩和实测都会向配置的服务发送上下文，可能计费，分别取得授权后再做。

### 多条对话同时失败

| 具体错误 | 为什么会影响续聊 | 怎样处理 |
|---|---|---|
| `provider not found`、`This chat uses …`、启动配置无效 | 显示名与配置键可能不同，旧线程仍引用切换前的提供方 | 对照会话设置、配置表键和实际入口。备份后用客户端切回有效提供方。缺少定义时从可信备份恢复原配置，重新加载并检查新请求 |
| `401`、`missing bearer` | 切换登录方式或代理后，请求可能仍走旧入口 | 核对目标域名、登录方式和代理是否运行。用原服务支持的方式重新登录或恢复授权路由。启动成功只能证明配置能加载 |
| `403`、`429`、`server_overloaded` | 预扣费失败、无模型权限、限流和过载需要分别处理 | 预扣不足时停下，由账户持有人处理。权限问题核对服务组和模型，限流或过载按服务提示等待 |
| `502`、`503 no available channel`、`model_not_found` | 模型列表能打开，实际生成通道仍可能不可用 | 检查本地代理和服务组是否能转发到该型号。如果只有压缩请求走错型号，按下一节恢复 |
| TLS、WebSocket 重连耗尽 | 系统代理、应用代理和固定节点可能走不同路径 | 核对实际接管流量的客户端，分别验证握手和流式回复。确认节点失效后，经授权恢复可用节点，保留证书校验 |

### 只有压缩失败，或压缩后又复发

Codex 会把较早的上下文整理成摘要，后续请求可以从摘要继续。原始记录仍可保留。**普通回复和压缩请求可能使用不同的模型设置**，所以要看失败的那次压缩实际调用了什么。

1. **保全现场。** 按完整会话 ID、主机和项目找到原线程，确认没有活动写入者及运行中的子任务。记录置顶、分区和归档状态，备份全部分片和相关数据库快照，校验哈希与副本完整性。
2. **恢复正确的模型。** 先核对本机 app-server 协议。若压缩仍引用已停用型号，用 `thread/resume` 明确指定已确认可用的 `model` 和 `modelProvider`。回读目标 ID 和实际路由，再调用 `thread/compact/start`。若仍走旧型号，停止重试，回查会话设置。
3. **等待压缩完成。** 返回 `{}` 只代表接收请求。等待对应的 `turn/completed`，确认状态为 `completed`、无错误，并且当前分支新增了 `contextCompaction`。核对原分片内容仍是当前文件的完整前缀。
4. **回到默认入口。** 关闭临时服务，在桌面端重新打开原对话，从最新成功轮下方继续。重发早期消息可能回到摘要之前的分支。若复发，先查父分支和压缩点，只有当前分支确实缺少所需摘要时才考虑重新压缩。

**何时才考虑临时扩大窗口？** 一次实测中，长窗口请求输入为 264,769 个词元，超过桌面默认有效窗口 258,400。确认模型支持后，仅在临时进程配置 500,000，实际有效窗口为 475,000。手动压缩后记录的上下文用量为 31,178，回到默认入口的新请求输入为 62,555，原对话回复了 `OK`。后两个数字来自不同阶段，不能直接用来算压缩率。期间也调整了推理强度和等待时间，无法单独确定断流原因。详见[协议示例和退出条件](skills/codex-provider-repair/references/compaction.md)。

### 只有重放旧消息时失败

即使这次只发了两个字，客户端也可能把旧工具调用、图片、音频或远端记录引用一并发给模型。先定位服务明确拒绝的输入项，再核对当前分支、续接分片和嵌套子线程。请求中的 `input[n]` 不能直接当作本地文件行号。

| 报错或特征 | 修复逻辑与已知结果 |
|---|---|
| CC Switch 切换后无法续接 `previous_response_id` | 新入口可能读不到上一次响应。已有案例经授权改用支持完整输入的 HTTP 路径，保留原登录方式，避开失效引用。先用合成输入核对兼容性 |
| `persisted-item lookup`、`rustponsesapi`、不接受自带 ID | 服务要求完整正文。确认内联内容齐全、接口允许空 ID 后，才考虑把可选记录 ID 等宽置为 `null`，保留工具配对用的 `call_id`。两条旧对话跨 11 个分片处理后分别通过实测 |
| `invalid_id_prefix`、要求 `msg_` | 对照消息、普通函数调用、自定义工具调用各自的 `msg_`、`fc_`、`ctc_`。曾定位到两条正式回复的类型错误，保留正文修正后恢复。禁止全局替换，改前缀也无法创建远端对象 |
| `reasoning.content` 长度应为零、密文验证失败 | 先查账号、模型和提供方兼容性。历史案例中修正被拒绝的推理字段后，又暴露一个失效密文项。需重新定位，优先原生压缩或从故障前恢复，不批删推理项或清空用户正文 |
| 纯文字续聊却报音频不支持 | 旧工具结果含内联音频，当前 URL 只是触发了历史重放。备份后用原生 `thread/resume` 与 `thread/compact/start` 生成文字摘要，再回读 `contextCompaction` 并在原线程实测 `OK`。本次实测成功，原音频保留。随后原线程继续完成视频转字幕任务，任务质量仍按独立字幕规则验收 |
| `invalid paginated history lineage`、无法翻页 | 删行或缩短一行会移动后续记录的字节位置。先从备份恢复偏移，再逐行检查 UTF-8 字节长度、换行、调用配对，并跨分片翻页。只比文件总大小会漏掉中间错位 |

当前工具只支持其中一类历史写入，即普通 JSONL 中符合条件的可选远端 ID。前缀、推理项和音频案例用于判断原因。具体限制见[备份、预览与失败回退](skills/codex-provider-repair/references/repair-lessons.md)。

## 长图文对话的四次判断

这条对话先报请求参数错误。最近一次成功请求约有 20.3 万输入词元，低于约 25.8 万的有效窗口。失败请求的实际输入量未知，无法照搬前面的超窗结论。

![缩短工具输出后仍失败，原生压缩完成后默认入口报预扣失败，额度补足后原对话连续完成两轮。](docs/figures/case.png)

[可编辑 SVG](docs/figures/case.svg) · [案例记录与验证范围](skills/codex-provider-repair/references/cases.md)

备份后临时缩短工具输出，参数错误依旧。经授权使用临时长窗口启动原生压缩，期间重连两次，最终生成摘要。随后恢复工具原文，逐字节确认两段原始历史均完整保留在文件开头。

回到默认设置后，服务明确返回 `403` 预扣费失败。此时保留已完成的压缩，暂停重试。账户补足额度后，使用者在原对话自行发送消息，先收到 `OK`，下一轮正常任务也完成了。**预扣费失败解释了压缩后的那次拒绝，最初参数错误的具体原因仍未确定。**

### 同一 `malformed_request` 在原线程复现

另一个长对话在普通续聊和最小测试中都收到 `malformed_request`。最近一次计量约 78k 输入词元，低于当时记录的 258.4k 窗口，历史工具调用配对完整。没有足够证据确定服务端拒绝了哪个字段。备份并校验原始分片后，使用原模型和提供方原生压缩，确认 `contextCompaction` 已写入且旧分片保持完整前缀。桌面端复测只回复 `OK`，原线程恢复。**压缩恢复了对话，底层格式错误原因仍未确定。** 详见[案例与验证范围](skills/codex-provider-repair/references/cases.md)。

## 压缩后又报音频不支持

如果文字测试通过，配音检查后又出现 `Audio input is not supported by this model`，先查最近一次有效摘要之后的工具输出。一次案例中，摘要内音频为 0，随后工具把一段本地 WAV 作为 `input_audio` 返回，当前分支又出现 1 个音频块。全历史的 2 个音频块分属不同阶段。

**先改变工具输出，再恢复当前分支。** 保留本地音频，用 ffprobe、FFmpeg 和本地语音识别返回文字。按授权压缩并核对有效分支，再用只读工具验证文字回传。见[复发排查](skills/codex-provider-repair/references/cases.md#工具重新返回音频)。

实测中，原线程先完成文字回复，再用 ffprobe 读取同一段 WAV。命令退出码为 0，模型正确复述了编码、采样率和时长，有效分支仍无音频输入。项目说明用于引导后续操作，不能从协议层拦截音频。

## 加密内容校验失败或提示账号绑定

遇到 `Upstream encrypted content error (details redacted)`，诊断脚本会标记为 `encrypted_redacted`。上游没有指出哪条记录失效。即使本地没有缺失密文，服务也可能拒绝续聊。若普通消息和原生压缩都报同一错误，先停止重试，检查最近有效摘要及后续轮次，保留原件。详见[上游隐藏错误详情](skills/codex-provider-repair/references/cases.md#上游隐藏错误详情)。

**压缩也失败时，可以保留原件，另建恢复分支。** 在用户同意后，选择不含旧工具状态的分支起点，补入已有摘要和近期可见问答的纯文字引用。一次实测中，新分支准确找回最后一条需求的开头，并连续完成两轮提示词改写。原线程的服务错误未消除。详见[分支恢复与验收](skills/codex-provider-repair/references/cases.md#纯文字恢复分支)。

| 最新报错 | 先核对什么 |
|---|---|
| `invalid_encrypted_content`、`encrypted content hydration failed` | 在当前分支定位服务点名的记录。全历史中缺失密文的条数不能用来确定故障项 |
| `account-bound history or file references` | 确认原账号与服务路由，检查历史和文件引用。不要把这一提示直接归因于某个附件 |

两例均在原模型和提供方下经授权生成原生摘要，随后原线程回复 `OK`。摘要改变后续请求使用的上下文，无法恢复其他账号的文件访问权限。详见[排查与实测范围](skills/codex-provider-repair/references/cases.md#加密校验与账号绑定)。

## 怎么确认修好了

- **数据完整**。核对原会话 ID、侧栏位置、旧消息和跨分片翻页。若做过等宽修复，逐行核对差异只包含已授权字段。
- **能在原入口续聊**。经授权在默认设置下发送一次最小测试，检查回复、完成事件和工具调用。若测试开始执行旧任务，立即中断并核对副作用。用户已正常续聊时无需补测。
- **出现新错误时重新判断**。按最新错误查下一层。写入中断就停止，保留快照和新增消息，在副本核对差异后回退。不要用旧备份覆盖新增对话，也不要直接改内部数据库。

## 安装

将仓库里的 [codex-provider-repair](skills/codex-provider-repair/SKILL.md) 整个目录复制到本机技能目录。已有同名技能时先备份并比较，避免覆盖自己的改动。以下命令在仓库根目录运行，适用于 macOS 或 Linux 的 POSIX shell。

```sh
dest="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$dest"
if [ ! -e "$dest/codex-provider-repair" ] && [ ! -L "$dest/codex-provider-repair" ]; then
  cp -R skills/codex-provider-repair "$dest/"
else
  echo '已有同名技能，未覆盖'
fi
```

在新会话里描述错误，或直接输入下面这句话。

> 使用 $codex-provider-repair 修复指定的 Codex 原对话。先只读定位，保留历史和置顶位置，不执行原任务。发测试消息前先征得我同意。

## 只读检查

建议使用 Python 3.9 或以上。普通 JSONL 无需第三方包。读取 .jsonl.zst 需要在运行脚本的 Python 环境中安装 zstandard。将下方 UUID 替换为从本机应用确认的目标 ID。

```sh
THREAD_ID='替换为完整 UUID'
python3 skills/codex-provider-repair/scripts/diagnose.py --thread-id "$THREAD_ID"
```

可用 `--codex-home` 指定实际数据根。脚本按 UUID 查找本机活动和归档分片，校验元数据，统计历史前缀疑点、媒体、压缩事件和提供方。数据库按只读模式打开。仅报告最近的 task_complete 分类，历史统计会包含旧分支和已解决的错误，不能替代应用当前状态。报告可能含自定义 provider 名称，公开前仍需检查。脚本不联网，不发送测试、不自动压缩。

读报告时，把 `compressed`（Zstandard 压缩文件数）与 `compactions`（上下文压缩事件数）分开看。两者都无法证明当前分支已使用摘要。`prefix_flags` 仅列出类型疑点。若 `historical_providers` 与 `index_providers` 不一致，先核实最新请求的实际去向。

以下命令分别用于核对提供方和预览可选 ID。只运行符合当前报错的那条。预览范围包含旧分支，命中数量不等于当前错误数量。

```sh
EXPECTED_PROVIDER='替换为已核实的配置键'
python3 skills/codex-provider-repair/scripts/repair_provider.py --thread-id "$THREAD_ID" --provider "$EXPECTED_PROVIDER" --dry-run
python3 skills/codex-provider-repair/scripts/repair_inline_history.py --thread-id "$THREAD_ID" --dry-run
```

## 安全边界和自测

- 原生压缩会把对话上下文发给配置的服务，并可能计费。先确认授权。没有测试时，应明确说明只做了静态验证。
- 旧版 provider 写库脚本已替换为只读检查。历史 ID 工具默认预览，只有明确使用 `--apply` 才原位处理普通 JSONL。执行前阅读[适用条件与回退](skills/codex-provider-repair/references/repair-lessons.md)。它依赖 lsof，无跨文件事务，不能用于活跃或混有压缩分片的会话。
- 备份会包含私人历史和数据库，请留在本机。提交问题时只提供脱敏的错误类别、客户端版本和复现条件。
- 本项目来自特定版本的实际案例，与 OpenAI 无隶属关系。数据库结构和 app-server 协议可能变化。以下测试仅使用临时合成数据，不会调用付费模型。

```sh
python3 -m unittest discover -s tests -v
python3 skills/codex-provider-repair/scripts/repair_inline_history.py --self-test
```

[MIT License](LICENSE)
