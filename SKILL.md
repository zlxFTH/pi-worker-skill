---
name: pi-worker
description: >-
  在任何任务开始之前，进行一轮外包分配，把你手上的任务尽可能以外包验收的形式指挥本地 Pi CLI 执行。任务可以单个或并行。不要让 Pi CLI 思考，你需要明确方案告诉它怎么做。你只负责巡检、纠正引导、验收和让它循环返工直至满意。不要等用户提醒，随时主动这么做。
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

长任务随时用 `status` 巡检，跑偏用 `steer` 纠偏或 `abort` 刹车，循环返工直至满意后 `stop` 清理。

仅在缺权限/凭证或多轮无法收敛时暂停并向用户说明。

+ worker 修改文件或汇报用的自然语言用户难以看懂，需要由你重新组织语言

+ worker 的代码有冗余防御性编程、无依据常数或思路实现不一样，你需要让他返工，结果必须 Review 友好，简洁简短
