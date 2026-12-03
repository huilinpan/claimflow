"""RQ worker：消费 Redis 队列里的评测任务，与 API 进程解耦。

用法（先启动 Redis / Memurai，并设置 CLAIMFLOW_QUEUE_BACKEND=rq）：
    python worker.py                 # 常驻，等待任务
    python worker.py --burst         # 处理完当前队列后退出，适合测试
    python worker.py --name eval-2   # 多开时区分 worker 名

横向扩展：在不同终端（或不同机器，共用同一 Redis + PostgreSQL）启动多个进程即可。
任务状态写 eval_jobs 表，API 不需要感知 worker 数量。
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from claimflow import config, observability, storage


def main():
    parser = argparse.ArgumentParser(description="ClaimFlow 评测任务 worker（RQ + Redis）")
    parser.add_argument("--burst", action="store_true", help="处理完当前队列后退出")
    parser.add_argument("--name", default=None, help="worker 名称，多开时便于区分")
    args = parser.parse_args()

    if config.queue_backend() != "rq":
        print("当前 CLAIMFLOW_QUEUE_BACKEND 不是 rq，worker 无事可做。")
        print("先设置环境变量：$env:CLAIMFLOW_QUEUE_BACKEND = 'rq'")
        return 1

    storage.init_db()

    from redis import Redis
    from rq import Queue
    from rq.worker import SimpleWorker

    connection = Redis.from_url(config.redis_url())
    try:
        connection.ping()
    except Exception as exc:
        print(f"无法连接 Redis：{config.redis_url()}（{exc}）")
        return 1

    queue = Queue(config.queue_name(), connection=connection)
    # 统一用 SimpleWorker：任务在 worker 进程内执行，9101 端口才能看到评测产生的指标。
    # 横向扩展靠启动多个 worker 容器/进程，不依赖 RQ 的 fork 子进程。
    worker = SimpleWorker([queue], connection=connection, name=args.name)
    print(f"worker {worker.name} 已启动：队列 {config.queue_name()}，Redis {config.redis_url()}")

    metrics_port = config.worker_metrics_port()
    metrics_server = observability.start_metrics_server(metrics_port)
    if metrics_server:
        print(f"worker 指标端口：0.0.0.0:{metrics_port}/metrics")
    else:
        print(f"worker 指标端口 {metrics_port} 启动失败，worker 继续运行")

    worker.work(burst=args.burst)
    return 0


if __name__ == "__main__":
    sys.exit(main())
