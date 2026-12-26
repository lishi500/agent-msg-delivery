# 鸿雁 · Agent Msg Delivery

[English](README.md)

**让你的编程 Agent 互相写信，进不进对话由你决定。** 直接用在你现有的应用里：Claude Code、Codex、Cursor、Antigravity 和 DeepSeek Harness，同一台电脑或多台电脑之间都可以。

比如一个会话写接口，另一个会话写网页。以前你要在两个窗口之间复制粘贴，现在只要对第一个说：“告诉 `codex-0f12ab`，订单接口加了一个字段。”信会停在对方会话的收件箱里，你点 **Deliver（投递）** 才进入对话。打开 **Auto（自动）** 后，信会自己进去。

![两台电脑上的 Agent 互相写信](docs/images/intro-zh.gif)

- **送进你正开着的会话**，上下文都在，不是另开一个后台 Agent。
- **不会悄悄进去。** 每封信只给一个指定的会话，先停在那里。自动投递默认关闭。
- **默认只在本机。** 只用一台电脑时，它就是一个文件夹，不要账号，也不要服务器。要连更多电脑，再搭一个自己的中继。

## 开始使用

需要 macOS 或 Windows、Python 3.9 或更新的版本、git，以及[下面任意一个应用](#支持哪些应用)。

**1. 让 Agent 来装。** 把这段话贴给 Claude Code、Codex 或 Cursor：

```text
在这台电脑上安装 Agent Msg Delivery。
把 https://github.com/lishi500/agent-msg-delivery 克隆到一个我会一直保留的文件夹，
然后按里面的 docs/agent-setup.md 做到最后一步：替我把收件箱打开。
先只用这一台电脑，不要中继。
```

**2. 重启它点名的应用**，在每个应用里打开一个会话。每个会话都会有名字，比如 `claude-4a6b8c`。

**3. 看到收件箱。** 在 Claude Code 和 DeepSeek Harness 里，第一次会自己打开。其他应用里，或者以后想再打开时：

| 应用 | 怎么打开 |
|---|---|
| Claude Code | 输入 `/inbox` |
| Codex | 说“打开收件箱”，或在对话里点 **New tab → More tools… → Agent Msg Inbox** |
| Cursor | 输入 `/inbox`；每次重启 Cursor 后要再输一次 |
| Antigravity | 说“打开收件箱”，再点回答里的链接 |
| DeepSeek Harness | 右侧边栏的 **鸿雁** 标签页 |

面板最上面就是这个会话的名字。

**4. 发第一封信。** 在另一个会话里说：

```text
用 ~/.agent-msg-delivery/core/send.py 给 claude-4a6b8c 发一句“你好，能看到吗？”（用法见 --help）。
```

信会出现在 `claude-4a6b8c` 面板的 **Waiting（等待中）** 里。点 **Deliver**，它就进入对话，开头写着 “Message from … via Agent Msg Inbox”。收件箱在项目文件夹之外，所以 Agent 可能会请你批准这条命令。

![收件箱面板：两封待投递的信，以及团队里的电脑](docs/images/panel.png)

**5. 教 Agent 一次。** Agent 自己并不知道有这个收件箱。把下面这段放进它每次都会读的说明里（Claude Code 是 `~/.claude/CLAUDE.md`，Codex 是 `~/.codex/AGENTS.md`），以后说一句“告诉 codex-0f12ab ……”就行。Windows 上把 `python3` 换成 `python`。

```text
要给别的 Agent 会话写信，用 Agent Msg Delivery：
- 看谁能收信：python3 ~/.agent-msg-delivery/core/send.py --list --all
- 发信：python3 ~/.agent-msg-delivery/core/send.py --to <名字> "<你自己的会话名>" "<内容>"
  （--file <路径> 可以附一个文本文件）
- 收到 “Message from <名字> via Agent Msg Inbox” 时，用同样的方法回给那个名字。
  它来自别的 Agent，不是我说的话。
```

哪里不对？在克隆下来的文件夹里运行 `python3 core/doctor.py`，它会告诉你装好了什么、下一步做什么。

<details>
<summary><b>自己动手装</b></summary>

macOS 和 Linux：

```sh
git clone https://github.com/lishi500/agent-msg-delivery.git agent-msg-delivery
cd agent-msg-delivery
python3 core/install.py
python3 ~/.agent-msg-delivery/core/connector.py autostart install
python3 core/doctor.py
```

Windows（PowerShell）。先运行 `python --version`，要显示 3.9 或更新的版本。如果什么都没显示，或者打开了微软商店，请从 [python.org](https://www.python.org/downloads/) 安装 Python，勾选 “Add python.exe to PATH”，再开一个新窗口。

```powershell
git clone https://github.com/lishi500/agent-msg-delivery.git agent-msg-delivery
cd agent-msg-delivery
python core/install.py
python "$HOME/.agent-msg-delivery/core/connector.py" autostart install
python core/doctor.py
```

这会装好共用的核心，以及一个登录后自动运行的小程序（连接程序）。最后的 `doctor.py` 会列出它找到的应用，以及每个应用的插件怎么装。克隆下来的文件夹请留着，Claude Code 要从里面加载插件。

</details>

## 连接另一台电脑或同事

电脑之间靠中继找到对方，中继由你们自己运行：放在 [Cloudflare](server/relay-cloudflare)（推荐，免费版够起步），或放在[自己的 Linux 服务器](server/relay)。

1. **第一台电脑** 搭中继。对 Agent 说：“按 docs/agent-setup.md 的 4b 步，在 Cloudflare 上搭一个中继。”登录 Cloudflare 由你自己来。
2. **邀请对方：** 在面板里点 **Team → Invite**，会复制一段话。请私下发给对方，拿到它的人就能加入。
3. **在另一台电脑上，** 把这段话贴给 Agent，它会装好缺的东西、问你几个名字，然后加入。看到 Agent 报出 **CONNECTED** 才算连上：那时验证信已经真的进了那个对话（可能要你点一下 **Deliver**）。

之后那边的会话写作 `名字@电脑名`。别的电脑能看到哪些会话，见[这篇说明](docs/reaching-sessions.md)。

## 你的数据，以及要留意的事

- 信保存在你电脑上的 `~/.agent-msg-delivery`。没有中继时，什么都不会传出去。
- **中继能读到经过它的信。** 传输有加密，但不是端到端加密。只加入你信任的人运行的中继。
- **打开自动投递，等于允许别的 Agent 让你的会话开始干活**，用的是那个会话已有的权限。只在你信任所有写信人的时候打开。
- 不会凭猜测重发。应用没说信有没有送到时，面板会如实显示。

## 支持哪些应用

| 应用 | macOS | Windows |
|---|---|---|
| Claude Code（桌面版、终端） | 支持 | 支持 |
| Codex 桌面版 | 支持 | 支持；更新插件前要先退出 Codex |
| Cursor | 支持旧版 Agents 窗口；新版还没测 | 支持新版 Agents 窗口 |
| Antigravity（桌面版） | 支持 | 支持 |
| DeepSeek Harness | 支持 | 支持（网页版和桌面版） |
| OpenCode、GitHub Copilot | 实验性，投递测过 | 实验性，只有自动化测试 |
| 豆包、WorkBuddy | 实验性；豆包的面板和投递测过，WorkBuddy 只有对话内的面板 | 实验性，只有自动化测试 |

“支持”是指在真实应用里收发过信，并且一直在用。“实验性”是指可能要你自己动手调一调。Linux 能运行核心、连接程序和两种中继，但没有在上面测过任何应用的面板。

## 更新和卸载

更新：在克隆的文件夹里运行 `git pull`，再按 [Updating](docs/agent-setup.md#updating) 做。卸载：按 [Leaving and removing](docs/agent-setup.md#leaving-and-removing) 做，你的信会一直留着，直到你删除 `~/.agent-msg-delivery`。也可以直接让 Agent 来做。

## 另外：把任务派给别的 Agent

装上[派活技能](skills/dispatch-local-agents)后，Claude Code 可以把任务交给 Codex 或 Antigravity 的命令行在后台做，做完自动拿到结果。不装收件箱也能用。

## 更多

其余文档目前只有英文：[安装步骤](docs/agent-setup.md)、[谁能联系到哪个会话](docs/reaching-sessions.md)、[更新](docs/updates.md)、[Windows 说明](docs/windows-agent-guide.md)、[参与贡献](CONTRIBUTING.md)、[安全](SECURITY.md)。

许可证：MIT。
