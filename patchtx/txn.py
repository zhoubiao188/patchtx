"""事务：把定位、校验、落盘、回读验证串成一个「要么全成、要么全无」的动作。

状态机：
    plan 失败          -> REJECTED   （磁盘零改动）
    闸门有 ERROR       -> REJECTED   （磁盘零改动）
    提交中途异常       -> ROLLED_BACK（已写部分全部退回）
    回读 sha 不一致    -> ROLLED_BACK
    全部通过           -> COMMITTED
"""

from __future__ import annotations

import time
import uuid

from patchtx.apply import apply_edits, plan_patch
from patchtx.gates import Gate, default_gates
from patchtx.match import Matcher
from patchtx.model import Finding, Level, Patch, Plan, Result, Status
from patchtx.overlay import Overlay, TreeChanged, sha16


class Transaction:
    def __init__(
        self,
        root,
        gates: list[Gate] | None = None,
        matcher: Matcher | None = None,
        ledger: dict | None = None,
    ):
        self.overlay = Overlay(root)
        self.gates = default_gates() if gates is None else gates
        self.matcher = matcher or Matcher()
        self.ledger = ledger if ledger is not None else {}

    # ---------- 对外 ----------

    def dry_run(self, patch: Patch) -> Plan:
        return plan_patch(patch, self.overlay, self.matcher)

    def run(self, patch: Patch) -> Result:
        t0 = time.perf_counter()
        fp = patch.fingerprint()
        if fp in self.ledger:
            plan = Plan(patch=patch)
            return Result(
                status=Status.DUPLICATE,
                patch=patch,
                plan=plan,
                findings=[
                    Finding(Level.INFO, "duplicate_patch", f"同一份补丁已应用过（{self.ledger[fp]}）")
                ],
                stats={"elapsed_ms": round((time.perf_counter() - t0) * 1000, 3)},
            )

        plan = plan_patch(patch, self.overlay, self.matcher)
        if not plan.ok:
            return Result(
                status=Status.REJECTED,
                patch=patch,
                plan=plan,
                findings=list(plan.findings),
                stats={**plan.stats, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3)},
            )

        staged, original = self._stage(plan)
        gate_findings: list[Finding] = []
        for gate in self.gates:
            try:
                found = gate.run(staged, original)
            except Exception as exc:  # 闸门自己炸了也不能放行
                found = [Finding(Level.ERROR, "gate_crash", f"校验器 {gate.name} 异常：{exc}")]
            gate_findings.extend(found)
            if any(f.level is Level.ERROR for f in found):
                break

        if any(f.level is Level.ERROR for f in gate_findings):
            self.overlay.unstage_all()
            return Result(
                status=Status.REJECTED,
                patch=patch,
                plan=plan,
                findings=list(plan.findings) + gate_findings,
                stats={**plan.stats, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3)},
            )

        txid = f"{int(time.time())}-{uuid.uuid4().hex[:6]}"
        for path, text in staged.items():
            self.overlay.stage(path, text)
        try:
            journal = self.overlay.commit(txid)
        except TreeChanged as exc:
            return Result(
                status=Status.ROLLED_BACK,
                patch=patch,
                plan=plan,
                findings=list(plan.findings) + gate_findings
                + [Finding(Level.ERROR, "commit_failed", str(exc))],
                stats={**plan.stats, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3)},
            )

        bad = self._reverify(journal)
        if bad:
            self.overlay.rollback(journal)
            return Result(
                status=Status.ROLLED_BACK,
                patch=patch,
                plan=plan,
                findings=list(plan.findings) + gate_findings
                + [Finding(Level.ERROR, "reverify", f"回读校验失败：{p}", p) for p in bad],
                stats={**plan.stats, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3)},
            )

        self.ledger[fp] = txid
        self.overlay.cleanup_journal(txid)
        return Result(
            status=Status.COMMITTED,
            patch=patch,
            plan=plan,
            findings=list(plan.findings) + gate_findings,
            journal=journal,
            stats={
                **plan.stats,
                "files": len(journal),
                "delta_lines": sum(j.delta_lines for j in journal),
                "txid": txid,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
            },
        )

    # ---------- 内部 ----------

    def _stage(self, plan: Plan) -> tuple[dict[str, str], dict[str, str]]:
        staged: dict[str, str] = {}
        original: dict[str, str] = {}
        for path in plan.paths:
            group = [r for r in plan.resolutions if r.edit.path == path and r.ok]
            if not group:
                continue
            try:
                before = self.overlay.read(path)
            except FileNotFoundError:
                before = ""
            original[path] = before
            if group[0].strategy == "create":
                staged[path] = group[0].new_text + "\n"
            else:
                staged[path] = apply_edits(before, group)
        return staged, original

    def _reverify(self, journal) -> list[str]:
        bad: list[str] = []
        for entry in journal:
            try:
                actual = sha16(self.overlay.read(entry.path))
            except FileNotFoundError:
                bad.append(entry.path)
                continue
            if actual != sha16(entry.after):
                bad.append(entry.path)
        return bad
