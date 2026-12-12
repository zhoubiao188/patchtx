"""命令行入口。给值班同学在服务器上临时查一眼用。"""

import argparse
import json

from app import api


def build_parser():
    parser = argparse.ArgumentParser(prog="tickets", description="工单系统的命令行壳")
    sub = parser.add_subparsers(dest="action", required=True)

    create = sub.add_parser("create", help="新建工单")
    create.add_argument("--title", required=True)
    create.add_argument("--body", default="")
    create.add_argument("--tag", action="append", dest="tags")

    listing = sub.add_parser("list", help="列工单")
    listing.add_argument("--offset", type=int, default=0)
    listing.add_argument("--limit", type=int, default=20)

    status = sub.add_parser("status", help="改状态")
    status.add_argument("id")
    status.add_argument("--status", required=True)

    for name in ("archive", "restore"):
        cmd = sub.add_parser(name, help=f"{name} 工单")
        cmd.add_argument("id")

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    payload = {k: v for k, v in vars(args).items() if k != "action"}
    print(json.dumps(api.dispatch(args.action, payload), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
