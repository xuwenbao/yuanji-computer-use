## ADDED Requirements

### Requirement: 输入前核对完整性级别
在发出键盘输入之前，适配器 SHALL 读取前台窗口进程的完整性级别。在点击、拖动或滚动之前，SHALL 读取该点处窗口（`WindowFromPoint` 再到根 owner）所属进程的完整性级别。目标进程级别高于 yuanji 自身、或无法确认（令牌拒绝、读不到）时，SHALL 拒绝该输入。检查按一次调用缓存，MUST NOT 对每个字符再查一遍。

#### Scenario: 目标进程更高
- **WHEN** 前台或点击处进程的完整性高于 yuanji
- **THEN** 不发出输入，MCP 原语返回 `forbidden`，消息以 `elevated_target:` 开头；`run_goal` 在该动作之前以 `aborted` 结束

#### Scenario: 读不到完整性
- **WHEN** 打开目标进程令牌被拒绝
- **THEN** 不发出输入，消息以 `target_unconfirmed:` 开头

### Requirement: 安全桌面直接检测
当前输入桌面不是 `Default`（UAC 安全桌面、锁屏）时 SHALL 拒绝输入。MUST 用输入桌面名称判断，MUST NOT 靠读鼠标位置。消息以 `secure_desktop:` 开头。

#### Scenario: UAC 或锁屏
- **WHEN** 输入桌面不是 `Default`
- **THEN** 不发出输入，原语 `forbidden`，`run_goal` 中止

### Requirement: 光标回读仍是后备
Windows 上点击仍 SHALL 在按下前尝试读回光标；读被拒绝时跳过该检查，完整性/桌面检查已经做过。

### Requirement: 门禁看点击处的应用
审批门禁 SHALL 对点击/拖动/滚动使用该点处的应用名，而不只是前台应用。
