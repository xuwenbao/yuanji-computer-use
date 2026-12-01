# 宿主路径

命令一律是安装目录里 `clicker.exe` 的绝对路径，参数是 `mcp`。默认目录是 `%LOCALAPPDATA%\Programs\clicker\clicker.exe`。

`clicker setup` 只合并或追加名为 `yuanji-computer-use` 的那一条。确认不了的路径它只打印，不写入。

| 宿主 | 配置 | 技能目录 | 重新加载 |
|---|---|---|---|
| Cursor 用户级 | `%USERPROFILE%\.cursor\mcp.json` | `%USERPROFILE%\.cursor\skills\yuanji-computer-use` | 重启 Cursor，或在 MCP 设置里刷新 |
| Cursor 项目级 | `<项目>\.cursor\mcp.json` | `<项目>\.cursor\skills\yuanji-computer-use` | 同上 |
| Claude Code | `claude mcp add --scope user\|project yuanji-computer-use -- "<exe>" mcp` | 用户级 `%USERPROFILE%\.claude\skills\yuanji-computer-use`，项目级 `<项目>\.claude\skills\yuanji-computer-use` | 新开一个 Claude Code 会话 |
| Claude Desktop | `%APPDATA%\Claude\claude_desktop_config.json`（只有用户级） | 不写入 | 退出并重新打开 Claude Desktop |
| Codex 用户级 | `%USERPROFILE%\.codex\config.toml` 的 `[mcp_servers.yuanji-computer-use]` | `%USERPROFILE%\.codex\skills\yuanji-computer-use` | 新开一个 Codex 会话 |
| WorkBuddy 用户级 | `%USERPROFILE%\.workbuddy\mcp.json` | `%USERPROFILE%\.workbuddy\skills\yuanji-computer-use` | 在「MCP 服务管理」→「我的 MCP」里找到 yuanji-computer-use，点「信任」，再新开一个会话。没信任之前 WorkBuddy 不会启动它 |
| WorkBuddy 项目级 | `<项目>\.workbuddy\mcp.json` | `<项目>\.workbuddy\skills\yuanji-computer-use` | 同上 |

JSON 宿主写入 `mcpServers.yuanji-computer-use`，其他条目保留。指向 `clicker.exe` 且参数是 `mcp` 的旧 `jev` 条目会删掉。写入前会把原文件复制为旁边的 `.bak`。Codex 里已经有 `[mcp_servers.yuanji-computer-use]` 时不改动；如果还留着 `[mcp_servers.jev]`，请用户自己删掉，这次不会改那一段。Claude Code 里如果还留着旧服务，运行 `claude mcp remove jev`。
