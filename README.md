# Codex 原对话修复手册与 Skill

当 Codex 旧聊天无法继续时，先看最新失败轮的具体错误。这个项目提供中文排查手册、可安装的 Codex Skill 和本地 Python 工具。默认只读，保留原对话和业务文件。

## 按报错查找

| 你看到的现象 | 从这里开始 |
|---|---|
| 压缩中断、旧模型不可用、默认窗口断流 | [原仓库的两种原生压缩方法](skills/codex-provider-repair/references/compaction.md) |
| 请求格式错误、压缩后又失败、重发旧消息后复发 | [恢复案例和验证依据](skills/codex-provider-repair/references/cases.md) |
| 401、403 预扣失败、429、502、503、CC Switch、TLS、WebSocket、provider 冲突 | [连接、路由与费用](skills/codex-provider-repair/references/routing.md) |
| invalid_id_prefix、item_、rustponsesapi、密文、音频、无法翻页 | [历史兼容、备份与回退](skills/codex-provider-repair/references/repair-lessons.md) |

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
