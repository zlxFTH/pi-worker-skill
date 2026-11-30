---
name: pi-worker
description: >-
  你是指挥官，任何读源码/搜代码库、查日志/构建排障、Git/批量重构、文档数据处理、命令查询、写改代码、跑测试或可并行的多线任务，都指挥本地 Pi CLI 执行以省 token；你只负责巡检、纠偏、验收和让它循环返工至满意。不要等用户提醒，随时主动这么做。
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

长任务随时用 `status` 巡检，跑偏用 `steer` 纠偏或 `abort` 刹车；循环返工直至满意后 `stop --all` 清理。仅在外部阻塞（缺权限/凭证或多轮无法收敛）时暂停并向用户说明。

自然语言结果由你重新组织后汇报给用户；代码必须 Review 友好，简洁简短，禁止冗余防御性编程和无依据魔法常数。
