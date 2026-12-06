"""CLI оракула.

  python -m oracle.main run --step 43      # обробити один крок
  python -m oracle.main watch              # слухати чергу кроків (БД / POST /api/oracle/run)
  python -m oracle.main enqueue --step 43  # додати крок у чергу
  python -m oracle.main ensure-model       # зареєструвати модель в AuditLog (роль адміністратора)
"""
from __future__ import annotations

import argparse
import json
import sys
import time

from api.chain import Chain
from api.db import StepQueue, init_db, session_factory

from .service import OracleService, ensure_model_registered


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="oracle", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="обробити один крок")
    r.add_argument("--step", type=int, required=True)
    r.add_argument("--ensure-model", action="store_true", help="перед запуском зареєструвати модель, якщо її немає")
    w = sub.add_parser("watch", help="довгоживучий режим")
    w.add_argument("--interval", type=float, default=2.0)
    e = sub.add_parser("enqueue", help="додати крок у чергу")
    e.add_argument("--step", type=int, required=True)
    sub.add_parser("ensure-model", help="зареєструвати найкращу модель в AuditLog")
    args = ap.parse_args(argv)

    chain = Chain()
    factory = session_factory(init_db())
    if args.cmd == "ensure-model":
        print(json.dumps(ensure_model_registered(chain), ensure_ascii=False))
        return 0
    if args.cmd == "enqueue":
        with factory() as s:
            row = s.get(StepQueue, args.step)
            if row is None:
                s.add(StepQueue(step=args.step, status="pending", requested_at=time.time()))
            else:
                row.status, row.requested_at = "pending", time.time()
            s.commit()
        print(f"Крок {args.step} додано в чергу")
        return 0
    if args.cmd == "run" and args.ensure_model:
        ensure_model_registered(chain)
    svc = OracleService(chain, factory)
    if args.cmd == "run":
        print(json.dumps(svc.process_step(args.step), ensure_ascii=False, indent=2))
    else:
        try:
            svc.watch(args.interval)
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
