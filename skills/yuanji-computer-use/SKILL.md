---
name: yuanji-computer-use
description: >
  用 yuanji-computer-use 操作这台 Windows 电脑上的桌面应用。用户要智能体点击、输入或完成一个桌面目标，
  且 yuanji-computer-use 的 MCP 工具已经可用时使用。做浏览器后端开发，或修改 yuanji-computer-use 仓库代码时不要使用。
---

# 使用 yuanji-computer-use

yuanji-computer-use 会真的移动鼠标、按键、切换窗口。每个原语动作的后果由调用方负责。

每个桌面任务都先调用 `run_goal`，把整个目标用一句话交给它。yuanji-computer-use 会自己打开应用、一步步做到底，返回回答、是否达成、每一个动作、运行目录和最后一屏。

- 目标写成可以检查的结果。屏幕上看不到的东西都写进目标：回复要带的事实、要原样输入的字，用引号括起来。
- 一次运行通常要一到三分钟，每做一个动作会报一次进度。等它返回，不要中途取消。
- 发送、删除、付款、提交这类撤不回的动作，先问用户，再写进目标。

`run_goal` 返回、目标没有达成时，才用单步工具：先看它的 `outcome`、`answer` 和最后一屏，再自己补完剩下几步，或者按它的报告改写目标再调用一次。单步时先 `inspect_screen` 拿到 `state_id` 和元素编号，再按这个编号操作。编号只对这一次读屏有效。点完或启动之后，用 `wait_for` 等到窗口或控件出现，不要反复调用 `inspect_screen` 轮询；`wait_for` 返回的 `state_id` 和编号同样只对这一次有效。

- `stale_state`：先重新读屏，再用新的 `state_id`。
- `busy`：另一个调用正占着桌面。稍后重试，不要连发。
- `forbidden`：这个应用不能操作。不要设法绕过。终端、UAC、锁屏、设置、任务管理器、yuanji-computer-use 自己，以及发起请求的宿主，都不能操作。IDE 只能点击和滚动，不能输入。

取消这次调用，或把鼠标推到屏幕左上角，都会在下一次输入前停下。

工具参数和错误种类见 [references/tools.md](references/tools.md)。
