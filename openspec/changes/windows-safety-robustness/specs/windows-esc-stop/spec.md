## ADDED Requirements

### Requirement: Esc 急停
yuanji 在主动操作时（armed）SHALL 允许用户按 Esc 停止。独立的轻量进程（只依赖 ctypes）安装 `WH_KEYBOARD_LL` 并跑自己的消息循环，父进程退出时它也退出。未 armed 时普通 Esc 不影响。每次 armed 时重新安装钩子。yuanji 自己注入的输入在 `dwExtraInfo` 里带按进程随机的标记，钩子忽略这些键；MUST NOT 只靠 `LLKHF_INJECTED`。`check_abort` 看到命名事件后抛出 `Abort('stopped by the user (Esc)')`，MCP 返回已有的 `aborted`。MUST NOT 读鼠标位置。MUST NOT 吞掉 Esc，按键要传到目标应用。`CLICKER_STOP_KEY` 默认 `esc`，`off` 关闭。

#### Scenario: 长输入中途按 Esc
- **WHEN** yuanji 正在逐字输入，用户按 Esc
- **THEN** 大约一秒内停止继续输入，调用以 `aborted` 结束

#### Scenario: yuanji 自己注入的 Esc
- **WHEN** yuanji 向目标应用发送 Esc
- **THEN** 急停不触发

### Requirement: 只松开自己按下的键
停止时 SHALL 只松开 yuanji 自己按下且尚未松开的键和鼠标按钮，MUST NOT 动用户正按着的键。`type_text` SHALL 在字符之间和和弦之前检查 abort，MUST NOT 在一次按下与对应抬起之间检查。

### Requirement: 子会话钩子在控制端
`JEV_SESSION=1` 时子进程 MUST NOT 安装钩子。钩子跑在控制端（控制台会话，物理键盘所在），经现有 `SessionChannel.cancel` 转给子会话。

### Requirement: 监听失败时 fail-open
监听进程启动失败或中途退出时，yuanji SHALL 继续发送输入，并在运行日志、`run.json` 和 `clicker status` 里给出明确警告，MUST NOT 因此拒绝输入。
