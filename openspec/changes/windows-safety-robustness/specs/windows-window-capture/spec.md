## ADDED Requirements

### Requirement: 按窗口截图
`CLICKER_CAPTURE` SHALL 为 `screen`、`auto` 或 `window`，默认 `screen`。`auto`：目标窗口在前台且未被遮挡时裁剪整屏；否则 `PrintWindow(PW_RENDERFULLCONTENT)`，使用 DWM 扩展框、DPI 感知尺寸、矩形未变检查和黑帧拒绝；再否则裁剪该窗口的屏幕区域并设置 `occluded_possible`（MUST NOT 隐瞒该标志）。窗口图像（及同进程弹出体）SHALL 贴到主屏尺寸画布上的屏幕位置，现有坐标计算保持不变。

#### Scenario: 被挡住时
- **WHEN** 目标窗口被挡住且 PrintWindow 不可用或被判为黑帧
- **THEN** 使用屏幕裁剪，`occluded_possible` 为真，并在 `inspect_screen` 中警告

### Requirement: 截图元数据
截图方式、`occluded_possible`、`window_capture_failed` SHALL 从截图子进程带回，出现在 `inspect_screen` 输出中，并写入 `run.json`。`occluded_possible` 时 inspect 输出 SHALL 带警告。

### Requirement: 指定应用截图
`inspect_screen` SHALL 接受可选的 `app` 与 `window_only`：截取该应用窗口且 MUST NOT 把它激活到前台。
