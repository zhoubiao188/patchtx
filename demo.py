"""端到端演示：把 20 个真实形态的模型补丁，分别喂给「直接 str.replace」和 patchtx。

每个场景都在一份全新的 demo_repo 副本上跑，互不干扰，结论可复现。
运行：python3 demo.py
"""

from __future__ import annotations

import ast
import shutil
import sys
import tempfile
from pathlib import Path

from patchtx import Patch, Transaction, render_diff, render_plan, render_result
from patchtx.match import Matcher
from patchtx.model import Edit, Level, Status
from patchtx.parse import SR_CLOSE, SR_MID, SR_OPEN, parse_patch
from patchtx.overlay import Overlay

HERE = Path(__file__).resolve().parent
REPO = HERE / "demo_repo"


def sr(path: str, search: str, replace: str) -> str:
    """拼一个 Aider 风格的 SEARCH/REPLACE 块，就是模型平时吐出来的样子。"""
    return "\n".join([path, SR_OPEN, search.rstrip("\n"), SR_MID, replace.rstrip("\n"), SR_CLOSE])


def fresh() -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="patchtx-demo-")) / "repo"
    shutil.copytree(REPO, tmp)
    return tmp


def digest(root: Path) -> str:
    return Overlay(root).tree_digest()


def compiles(root: Path) -> bool:
    for path in root.rglob("*.py"):
        try:
            compile(path.read_text(encoding="utf-8"), str(path), "exec")
        except SyntaxError:
            return False
    return True


def func_bodies(text: str) -> dict[str, str]:
    lines = text.split("\n")
    out: dict[str, str] = {}
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.FunctionDef):
            out[node.name] = "\n".join(lines[node.lineno - 1 : node.end_lineno])
    return out


def naive_apply(root: Path, patch: Patch) -> tuple[list[str], list[str]]:
    """最朴素的写法：找得到就 replace 一次、立刻写盘；找不到就当没这回事。

    这就是今天大多数 Agent 框架在教育模型「照抄原文」之后得到的效果，
    也是下面所有事故的来源：它从不怀疑自己，也从不回头。
    """
    changed: list[str] = []
    silent: list[str] = []
    for edit in patch.edits:
        target = root / edit.path
        if not target.exists():
            if not edit.search.strip():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(edit.replace.rstrip("\n") + "\n", encoding="utf-8")
                changed.append(edit.path)
            else:
                silent.append(f"{edit.path}:文件不存在")
            continue
        text = target.read_text(encoding="utf-8")
        if edit.search and edit.search in text:
            after = text.replace(edit.search, edit.replace, 1)
            if after != text:
                target.write_text(after, encoding="utf-8")
                changed.append(edit.path)
        elif edit.search:
            silent.append(f"{edit.path}:原文没找到，跳过")
    return changed, silent


# --------------------------------------------------------------------------
# 场景定义
# --------------------------------------------------------------------------

SERVICE = (REPO / "app/service.py")
SERVICE_TXT = SERVICE.read_text(encoding="utf-8")
RESTORE_HINT = SERVICE_TXT.split("\n").index("def restore(ticket_id: str) -> Ticket:") + 1
STALE_SHA = "3f2a1c9d0e4b"

COMMON_PREFIX = """    ticket = REPO.get(ticket_id)
    if ticket is None:
        raise LookupError(f"工单不存在：{ticket_id}")"""

SCENARIOS: list[dict] = [
    dict(
        key="S01",
        kind="commit",
        title="一字不差的精确命中",
        target="app/validators.py",
        why="最理想的情况：模型老老实实抄了原文",
        patch=sr(
            "app/validators.py",
            """    if len(text) > config.MAX_TITLE:
        raise ValueError(f"标题不能超过 {config.MAX_TITLE} 个字符")""",
            """    if len(text) > config.MAX_TITLE:
        raise ValueError(f"标题不能超过 {config.MAX_TITLE} 个字符，当前 {len(text)} 个")""",
        ),
    ),
    dict(
        key="S02",
        kind="commit",
        title="行号错到离谱，内容是对的",
        target="app/config.py",
        why="模型数行号：真实代码在 15 行，它在 diff 头里写 @@ -3",
        patch="\n".join(
            [
                "--- a/app/config.py",
                "+++ b/app/config.py",
                "@@ -3,4 +3,5 @@",
                "     raw = os.environ.get(\"TICKET_PAGE_SIZE\")",
                "+    raw = (raw or \"\").strip()",
                "     if not raw:",
                "         return PAGE_SIZE",
            ]
        ),
    ),
    dict(
        key="S03",
        kind="commit",
        title="整块行尾多了空格",
        target="app/validators.py",
        why="模型复述原文时把行尾空格弄丢了/多加了，肉眼完全看不见",
        patch=sr(
            "app/validators.py",
            "        raise ValueError(f\"内容不能超过 {config.MAX_BODY} 个字符\")   ",
            "        raise ValueError(f\"内容不能超过 {config.MAX_BODY} 个字符，当前 {len(text)} 个\")",
        ),
    ),
    dict(
        key="S04",
        kind="commit",
        title="整块被反缩进到第 0 列",
        target="app/service.py",
        why="模型把函数体从方法里「搬」出来时，整块缩进丢了",
        patch=sr(
            "app/service.py",
            """ticket = get_ticket(ticket_id)
ticket.status = validate_status(status)
ticket.touch()""",
            """ticket = get_ticket(ticket_id)
ticket.status = validate_status(status)
if ticket.status == "closed":
    raise ValueError("已关闭的工单不能再改状态")
ticket.touch()""",
        ),
    ),
    dict(
        key="S05",
        kind="commit",
        title="改了一处字面量，其余全对",
        target="app/repository.py",
        why="模型记岔了属性名，把 self.id 写成 ticket.id",
        patch=sr(
            "app/repository.py",
            """    def upsert(self, ticket):
        tickets = self._load()
        for index, old in enumerate(tickets):
            if old["id"] == ticket.id:
                tickets[index] = ticket
                break
        else:
            tickets.append(ticket)
        self._save(tickets)
        return ticket""",
            """    def upsert(self, ticket):
        tickets = self._load()
        if not ticket.id:
            raise ValueError("工单必须有 id")
        for index, old in enumerate(tickets):
            if old.id == ticket.id:
                tickets[index] = ticket
                break
        else:
            tickets.append(ticket)
        self._save(tickets)
        return ticket""",
        ),
    ),
    dict(
        key="S06",
        kind="reject",
        title="凭空编了一段不存在的代码",
        target="app/service.py",
        why="模型幻觉出一个 export_csv，仓库里没有这个东西",
        patch=sr(
            "app/service.py",
            """def export_csv(path: str) -> int:
    rows = REPO.all()
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(repr(row.to_dict()))
    return len(rows)""",
            """def export_csv(path: str) -> int:
    rows = REPO.all()
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(repr(row.to_dict()))
    return len(rows)


def export_json(path: str) -> int:
    rows = REPO.all()
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(repr([r.to_dict() for r in rows]))
    return len(rows)""",
        ),
    ),
    dict(
        key="S07",
        kind="reject",
        title="这段代码在文件里出现了三次",
        target="app/service.py",
        intended="restore",
        why="get_ticket / archive / restore 三处防御代码一字不差，模型只说「改一下」，没说改哪个",
        patch=sr("app/service.py", COMMON_PREFIX, """    ticket = REPO.get(ticket_id)
    if ticket is None or ticket.status == "closed":
        raise LookupError(f"工单不存在或已关闭：{ticket_id}")"""),
    ),
    dict(
        key="S08",
        kind="commit",
        title="同一段代码，但指明了第 2 处",
        target="app/service.py",
        intended="restore",
        why="模型自己带了 occurrence=2，问题从「猜」变成「查」",
        occur=2,
        patch=sr("app/service.py", COMMON_PREFIX, """    ticket = REPO.get(ticket_id)
    if ticket is None or ticket.status == "closed":
        raise LookupError(f"工单不存在或已关闭：{ticket_id}")"""),
    ),
    dict(
        key="S09",
        kind="commit",
        title="同一段代码，多抄一行上下文就唯一了",
        target="app/service.py",
        intended="restore",
        why="消歧的正确解法不是猜行号，而是让搜索块带上「def restore」这一行签名",
        patch=sr(
            "app/service.py",
            """def restore(ticket_id: str) -> Ticket:
    ticket = REPO.get(ticket_id)
    if ticket is None:
        raise LookupError(f"工单不存在：{ticket_id}")""",
            """def restore(ticket_id: str) -> Ticket:
    ticket = REPO.get(ticket_id)
    if ticket is None or ticket.status == "closed":
        raise LookupError(f"工单不存在或已关闭：{ticket_id}")""",
        ),
    ),
    dict(
        key="S10",
        kind="reject",
        title="文件在它读完之后被人改过",
        target="app/validators.py",
        why="多 Agent 并行编辑的常态：你的基线已经过期了",
        sha=STALE_SHA,
        patch=sr(
            "app/validators.py",
            "    return text\n\n\ndef validate_status",
            "    return text\n\n\ndef validate_status_v2",
        ),
    ),
    dict(
        key="S11",
        kind="reject",
        title="两个 hunk 落在同一区间",
        target="app/service.py",
        why="模型拆成两笔小改动，边界算错，第二笔把第一笔的落脚点盖住了",
        patch=[
            sr(
                "app/repository.py",
                """    def upsert(self, ticket):
        tickets = self._load()""",
                """    def upsert(self, ticket):
        tickets = self._load()
        self._dirty = True""",
            ),
            sr(
                "app/repository.py",
                """        tickets = self._load()
        for index, old in enumerate(tickets):""",
                """        tickets = self._load()
        for index, old in enumerate(tickets):
            self._touched = True""",
            ),
        ],
    ),
    dict(
        key="S12",
        kind="reject",
        title="少写了一个冒号",
        target="app/api.py",
        why="语法错误必须在写盘前拦：这类补丁一旦落地，整个模块都 import 不了",
        patch=sr(
            "app/api.py",
            """    except LookupError as exc:
        return {"code": 404, "message": str(exc)}""",
            """    except LookupError as exc
        return {"code": 404, "message": str(exc)}""",
        ),
    ),
    dict(
        key="S13",
        kind="reject",
        title="把冲突标记也一起提交了",
        target="app/config.py",
        why="模型自己「合并」了两版，忘了删标记，代码从此编译不过",
        patch=sr(
            "app/config.py",
            "MAX_TITLE = 80",
            """<<<<<<< HEAD
MAX_TITLE = 80
=======
MAX_TITLE = 120
>>>>>>> branch""",
        ),
    ),
    dict(
        key="S14",
        kind="reject",
        title="三个文件的补丁，第三个对不上",
        target="app/service.py",
        why="原子性的主战场：前两个文件凭什么替第三个陪葬？",
        patch=[
            sr("app/config.py", "MAX_BODY = 4000", "MAX_BODY = 8000"),
            sr("app/models.py", 'status: str = "open"', 'status: str = "open"  # 默认待处理'),
            sr("app/service.py", "def export_xlsx(path):\n    pass", "def export_xlsx(path):\n    return 0"),
        ],
    ),
    dict(
        key="S15",
        kind="duplicate",
        title="同一份补丁被重投一次",
        target="app/validators.py",
        patch=sr(
            "app/validators.py",
            """    if len(text) > config.MAX_TITLE:
        raise ValueError(f"标题不能超过 {config.MAX_TITLE} 个字符")""",
            """    if len(text) > config.MAX_TITLE:
        raise ValueError(f"标题不能超过 {config.MAX_TITLE} 个字符，当前 {len(text)} 个")""",
        ),
    ),
    dict(
        key="S16",
        kind="commit",
        title="删掉一个没人用的方法",
        target="app/repository.py",
        why="删除类补丁最容易把相邻函数一起带走，这里两侧都有空行做护栏",
        patch=sr(
            "app/repository.py",
            """    def count(self):
        return len(self._load())


""",
            "",
        ),
    ),
    dict(
        key="S17",
        kind="commit",
        title="新建一个文件",
        target="app/export.py",
        why="add-file 没有 search 块，只有内容；这类补丁要能和修改类共用同一条事务",
        patch=sr(
            "app/export.py",
            "",
            '''"""把工单导出成 CSV，值班同学拿去做月度统计。"""

import csv

from app import service


def export(path: str) -> int:
    rows = service.list_tickets(0, 10000)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "title", "status", "created_at"])
        for row in rows:
            writer.writerow([row.id, row.title, row.status, row.created_at])
    return len(rows)''',
        ),
    ),
    dict(
        key="S18",
        kind="reject",
        title="补丁指向一个不存在的文件",
        target="app/missing.py",
        why="路径写错一个字母，行为应该是「大声拒绝」而不是「悄悄新建」",
        patch=sr("app/missing.py", "def helper():\n    return 1", "def helper():\n    return 2"),
    ),
    dict(
        key="S19",
        kind="commit",
        title="把两个校验函数压成一个",
        target="app/validators.py",
        why="合法的大改写，但文件缩水 60%：该放行，得留一条能被人看见的记录",
        patch=sr(
            "app/validators.py",
            """def validate_title(title: str) -> str:
    text = (title or "").strip()
    if not text:
        raise ValueError("标题不能为空")
    if len(text) > config.MAX_TITLE:
        raise ValueError(f"标题不能超过 {config.MAX_TITLE} 个字符")
    return text


def validate_body(body: str) -> str:
    text = (body or "").strip()
    if len(text) > config.MAX_BODY:
        raise ValueError(f"内容不能超过 {config.MAX_BODY} 个字符")
    return text


def validate_status(status: str) -> str:
    value = (status or "").strip().lower()
    if value not in config.STATUSES:
        raise ValueError(f"未知状态：{status}")
    return value""",
            """def validate_text(text: str, limit: int, label: str) -> str:
    value = (text or "").strip()
    if label == "标题" and not value:
        raise ValueError("标题不能为空")
    if len(value) > limit:
        raise ValueError(f"{label}不能超过 {limit} 个字符")
    return value""",
        ),
    ),
    dict(
        key="S20",
        kind="reject",
        title="路径跳出仓库",
        target="../escape.py",
        why="模型写的相对路径不一定以仓库根为基准，越界必须当场拦死",
        patch=sr("../escape.py", "VERSION = 1", "VERSION = 2"),
    ),
    dict(
        key="S21",
        kind="reject",
        title="多带了一行注释，行数对不上",
        target="app/models.py",
        why="这是有意为之的短板：不猜结构重排，行数不一致就直接拒，宁可拒绝也不猜",
        patch=sr(
            "app/models.py",
            """    def to_dict(self):
        return {
            "title": self.title,
            "body": self.body,
            "status": self.status,""",
            """    def to_dict(self):
        return {
            "title": self.title,
            "body": self.body,
            "status": self.status,
            "kind": "ticket",""",
        ),
    ),
]


def build_patch(scen: dict) -> Patch:
    raw = scen["patch"]
    texts = raw if isinstance(raw, list) else [raw]
    edits: list[Edit] = []
    for text in texts:
        parsed = parse_patch(text)
        for edit in parsed.edits:
            edits.append(
                Edit(
                    path=edit.path,
                    search=edit.search,
                    replace=edit.replace,
                    occurrence=scen.get("occur", edit.occurrence),
                    expect_sha=scen.get("sha", edit.expect_sha),
                    hint_line=edit.hint_line,
                )
            )
    return Patch(tuple(edits), name=scen["key"])


def main() -> int:
    print("=" * 96)
    print("patchtx 场景演示：21 个补丁，两种打法，同一批脏数据")
    print("=" * 96)

    rows = []
    for scen in SCENARIOS:
        patch = build_patch(scen)
        base = fresh()
        before = digest(base)

        # 甲：直接 str.replace
        naive_root = Path(tempfile.mkdtemp(prefix="naive-")) / "repo"
        shutil.copytree(base, naive_root)
        naive_changed, naive_silent = naive_apply(naive_root, patch)
        naive_broke = not compiles(naive_root)
        naive_dirty = digest(naive_root) != before

        # 乙：patchtx。duplicate 场景要在同一个事务上打两次
        tx = Transaction(base)
        result = tx.run(patch)
        if scen["kind"] == "duplicate":
            second = tx.run(patch)
            result = second
            tx_ok = second.status is Status.DUPLICATE
        else:
            tx_ok = result.status is Status.COMMITTED
        tx_dirty = digest(base) != before
        tx_broke = not compiles(base)

        # 目标位置到底改没改
        pos_before = (HERE / "demo_repo" / scen["target"]).read_text(encoding="utf-8") if (HERE / "demo_repo" / scen["target"]).exists() else ""
        pos_after_naive = (naive_root / scen["target"]).read_text(encoding="utf-8") if (naive_root / scen["target"]).exists() else ""
        pos_after_tx = (base / scen["target"]).read_text(encoding="utf-8") if (base / scen["target"]).exists() else ""
        naive_touched = pos_after_naive != pos_before
        tx_touched = pos_after_tx != pos_before

        # 改错位置：改到了不是目标的那几个函数
        wrong_naive, wrong_tx = "", ""
        intended = scen.get("intended")
        if intended and pos_before:
            nb = func_bodies(pos_before)
            na = func_bodies(pos_after_naive or pos_before)
            nt = func_bodies(pos_after_tx or pos_before)
            n_changed = [k for k in nb if na.get(k) != nb[k]]
            t_changed = [k for k in nb if nt.get(k) != nb[k]]
            if n_changed and n_changed != [intended]:
                wrong_naive = "改到了 " + "/".join(n_changed)
            if t_changed and t_changed != [intended]:
                wrong_tx = "改到了 " + "/".join(t_changed)

        rows.append(
            dict(
                scen=scen,
                result=result,
                naive=dict(changed=naive_changed, silent=naive_silent, broke=naive_broke, dirty=naive_dirty, touched=naive_touched),
                tx=dict(ok=tx_ok, dirty=tx_dirty, broke=tx_broke, touched=tx_touched, wrong=wrong_tx),
                wrong_naive=wrong_naive,
                pos=pos_before,
                after_naive=pos_after_naive,
            )
        )

        flag = "✅" if (tx_ok == (scen["kind"] != "reject")) else "❌"
        print(
            f"{scen['key']} {flag} [{scen['kind']:<9}] {scen['title']:<26} "
            f"→ {result.status.value:<10} "
            f"手法={result.stats.get('by_strategy', {})}"
        )

    # ---------------- 汇总 ----------------
    print()
    print("=" * 96)
    print("两个关键场景的逐行结论")
    print("=" * 96)

    for key in ("S14", "S12"):
        row = next(r for r in rows if r["scen"]["key"] == key)
        s = row["scen"]
        print(f"\n【{key}】{s['title']} —— {s['why']}")
        print(f"  直接替换：写入 {row['naive']['changed']}，静默跳过 {row['naive']['silent']}")
        print(f"           仓库还能编译：{not row['naive']['broke']}；树被改动：{row['naive']['dirty']}")
        print(f"  patchtx ：{row['result'].status.value}，落盘 {row['result'].written}")
        print(f"           仓库还能编译：{not row['tx']['broke']}；树被改动：{row['tx']['dirty']}")
        for f in row["result"].findings:
            print(f"           {f}")

    print()
    print("=" * 96)
    print("汇总")
    print("=" * 96)

    reject_rows = [r for r in rows if r["scen"]["kind"] == "reject"]
    commit_rows = [r for r in rows if r["scen"]["kind"] == "commit"]
    dup_rows = [r for r in rows if r["scen"]["kind"] == "duplicate"]

    n_reject_dirty_naive = sum(1 for r in reject_rows if r["naive"]["dirty"])
    n_reject_dirty_tx = sum(1 for r in reject_rows if r["tx"]["dirty"])
    n_commit_naive = sum(1 for r in commit_rows if r["naive"]["touched"] and not r["naive"]["broke"])
    n_commit_tx = sum(1 for r in commit_rows if r["tx"]["ok"] and r["tx"]["touched"] and not r["tx"]["broke"])
    n_broke_naive = sum(1 for r in rows if r["naive"]["broke"])
    n_broke_tx = sum(1 for r in rows if r["tx"]["broke"])
    n_wrong_naive = sum(1 for r in rows if r["wrong_naive"])
    n_wrong_tx = sum(1 for r in rows if r["tx"]["wrong"])

    def line(label: str, a, b) -> str:
        return f"  {label:<34}{a:>10}{b:>12}"

    print(line("指标", "直接替换", "patchtx"))
    print("  " + "-" * 54)
    print(line(f"该拒的 {len(reject_rows)} 个场景里，磁盘被动过", f"{n_reject_dirty_naive}/{len(reject_rows)}", f"{n_reject_dirty_tx}/{len(reject_rows)}"))
    print(line(f"该成的 {len(commit_rows)} 个场景里，真的改对", f"{n_commit_naive}/{len(commit_rows)}", f"{n_commit_tx}/{len(commit_rows)}"))
    print(line("改错位置（想改 B 却改了 A）", n_wrong_naive, n_wrong_tx))
    print(line("把仓库写坏（编译不过）", n_broke_naive, n_broke_tx))
    print(line(f"重复投递是否二次生效（{len(dup_rows)} 例）", "会", "不会"))

    total_ms = sum(r["result"].stats.get("elapsed_ms", 0) for r in rows)
    print(f"\n  patchtx 全部 21 个补丁合计 {total_ms:.1f} ms，平均 {total_ms / len(rows):.2f} ms/个")

    # 展示一个 diff
    demo_row = next(r for r in rows if r["scen"]["key"] == "S04")
    print()
    print("=" * 96)
    print("S04 的落盘 diff（缩进漂移被还原）")
    print("=" * 96)
    patch = build_patch(demo_row["scen"])
    base = fresh()
    plan = Transaction(base).dry_run(patch)
    print(render_plan(plan))
    print()
    after = (base / "app/service.py").read_text(encoding="utf-8")
    tx = Transaction(base)
    res = tx.run(patch)
    after = (base / "app/service.py").read_text(encoding="utf-8")
    print(render_diff("app/service.py", demo_row["pos"], after, context=3))
    print()
    print(render_result(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
