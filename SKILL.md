---
name: pi-worker
description: >-
  你是指挥官，在任何任务开始之前，进行一轮外包评估，尽可能让你自己少动手做。将例如修改，测试等 dirty work 可以外包验收的任务指挥本地 Pi CLI 执行。目的是节省 token，允许耗费更多执行时间。外包任务可以是单个，也可以并行。你只负责巡检、纠正引导、验收和让它循环返工直至满意。不要等用户提醒，随时主动这么做。
---

依赖 `uv` 管理 Python（未安装时先按官网安装：https://docs.astral.sh/uv/ ）。控制脚本：`scripts/pi_ctl.py`（相对本 skill 目录）

```sh
uv run scripts/pi_ctl.py run [-w <name>] [--bg] "任务" [-- <pi参数>]  # 执行任务（默认 worker 为 default，-w 为任意名称字符串）
uv run scripts/pi_ctl.py ls                                           # 查看所有 worker 状态
uv run scripts/pi_ctl.py status [-w <name>] [-n 20]                   # 查看进度和输出
uv run scripts/pi_ctl.py steer [-w <name>] "纠正意见"                 # 运行中插话引导，不丢上下文
uv run scripts/pi_ctl.py abort [-w <name>]                            # 走偏时中止当前轮，保留数据
uv run scripts/pi_ctl.py wait [-w <name>]                             # 等待后台 worker 完成并取结果
uv run scripts/pi_ctl.py stop [-w <name> | --all]                     # 关闭单个或全部 worker 并清理临时文件
```

长任务随时用 `status` 巡检，跑偏用 `steer` 纠偏或 `abort` 刹车；循环返工直至满意后 `stop` 清理。

仅在外部阻塞（缺权限/凭证或多轮无法收敛）时暂停并向用户说明。

worker 修改文件或汇报用的自然语言，结果需要由你重新组织后汇报给用户；

worker 的代码经常有冗余防御性编程、无依据常数或思路实现和你的想法不一样，结果必须 Review 友好，简洁简短，你需要让他返工；
