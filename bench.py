"""合成台架：把「模型补丁的脏」拆成 7 种漂移，逐桶统计落点是否正确。

三种打法同场竞技：
  甲 direct    str.replace(search, replace, 1)      —— 今天大多数 Agent 在用的东西
  乙 fuzz      近似 GNU patch --fuzz=2：信 hunk 行号 + 首尾各容忍 2 行不一致
  丙 patchtx   四道归一化 + 两端锚定 + 同分拒绝

判分标准只有一条：**最终替换落在原始块的真实位置上**才算对。
落对了位置但改了别处的（比如把后面复制出来的那段改了），算错——这种错最贵，
因为它不报错、编译也过、测试说不定也过。

运行：python3 bench.py
"""

from __future__ import annotations

import difflib
import random
import time
from dataclasses import dataclass

from patchtx.match import Matcher
from patchtx.model import Edit
from patchtx.overlay import Overlay, sha16

SEED = 20261212
PER_BUCKET = 40
BLOCK_LINES = 5


# --------------------------------------------------------------------------
# 构造一个「像真项目」的文件：60 个函数，块与块之间没有偶然重复
# --------------------------------------------------------------------------

WORDS = ["payload", "window", "cursor", "bucket", "ledger", "stream", "shard", "quota", "batch", "token"]


def make_source(n_funcs: int = 60, seed: int = SEED) -> str:
    rng = random.Random(seed)
    words = rng.sample(WORDS, len(WORDS))
    out = ['"""合成语料：用来测定位精度，不是给人读的。"""', "", "import os", "", ""]
    for i in range(n_funcs):
        w = words[i % len(words)]
        cap = 100 + i
        out += [
            f"def step_{i:02d}_{w}(payload):",
            f'    """第 {i} 步：{w} 处理。"""',
            f'    {w} = payload.get("{w}", 0)',
            f"    limit = {cap}",
            f"    if {w} > limit:",
            f'        raise ValueError("{w} 超过上限 {cap}")',
            f"    {w} = {w} * 2 + {i}",
            f"    return {w}",
            "",
            "",
        ]
    return "\n".join(out)


def blocks_of(text: str, size: int = BLOCK_LINES) -> list[tuple[int, list[str]]]:
    """取每个函数体的第 2 行起 size 行，作为「模型抄下来的搜索块」。"""
    lines = text.split("\n")
    out: list[tuple[int, list[str]]] = []
    for i, line in enumerate(lines):
        if not line.startswith("def "):
            continue
        start = i + 2
        chunk = lines[start : start + size]
        if len(chunk) == size and all(l.strip() for l in chunk):
            joined = "\n".join(chunk)
            if text.count(joined) == 1:      # 只要在全文里唯一的块
                out.append((start, chunk))
    return out


# --------------------------------------------------------------------------
# 漂移注入
# --------------------------------------------------------------------------


@dataclass
class Sample:
    bucket: str
    search: str
    replace: str
    true_start: int
    text: str
    hint: int
    expect_sha: str | None


def inject(bucket: str, chunk: list[str], text: str, start: int, rng: random.Random) -> Sample:
    drift = rng.choice([1, 2, 3, -1, -2, -3])     # 模型数出来的行号总有点偏
    hint = max(0, start + drift)
    pre_change = text
    if bucket == "clean":
        search = list(chunk)
    elif bucket == "trailing":
        search = [l + "   " for l in chunk]
    elif bucket == "indent":
        search = ["  " + l for l in chunk]
    elif bucket == "mutate":
        # 模型顺手把默认值写成了 1（它「觉得」应该是 1），其余一字不差
        search = list(chunk)
        search[0] = search[0].replace(", 0)", ", 1)")
    elif bucket == "drop":
        search = [l for i, l in enumerate(chunk) if i != 2]
    elif bucket == "dup":
        search = list(chunk)
        # 另一个 Agent 刚在原块之前插了一段一模一样的代码。
        # 注意：hint 是「插入之前」数出来的行号，指向的正是那段副本。
        lines = text.split("\n")
        lines[start:start] = ["def copied_copy(payload):", "    pass"] + list(chunk) + [""]
        text = "\n".join(lines)
        start += len(chunk) + 3
    elif bucket == "stale":
        # 模型读过文件之后，别人又改了同一个文件；块的位置没动，但基线已经过期
        text = text + "\n\n# 同事刚补的一行，位置在文末\n"
        search = list(chunk)
    else:
        search = list(chunk)

    replace_block = list(search)
    replace_block[-1] = "    return 0  # 打补丁"      # 让替换块一定与原文不同
    return Sample(
        bucket=bucket,
        search="\n".join(search),
        replace="\n".join(replace_block),
        true_start=start,
        text=text,
        hint=hint,
        expect_sha=sha16(pre_change) if bucket == "stale" else None,
    )


# --------------------------------------------------------------------------
# 三种打法：只判「落点对不对」，不管读写
# --------------------------------------------------------------------------


def direct(sample: Sample) -> tuple[str, int | None]:
    text, search = sample.text, sample.search
    if search and search in text:
        index = text.index(search)
        return "hit", text[:index].count("\n")
    return "miss", None


def fuzz(sample: Sample, fuzz_lines: int = 2) -> tuple[str, int | None]:
    """近似 GNU patch：从 hunk 行号出发上下扫，允许首尾各 fuzz 行不一致。"""
    hay = sample.text.split("\n")
    need = sample.search.split("\n")
    width = len(need)
    if width <= 2 * fuzz_lines:
        return "miss", None
    core_need = [l.rstrip() for l in need[fuzz_lines : width - fuzz_lines]]
    for delta in range(0, 200):
        for start in (sample.hint + delta, sample.hint - delta):
            if start < 0 or start + width > len(hay):
                continue
            core = [l.rstrip() for l in hay[start + fuzz_lines : start + width - fuzz_lines]]
            if core == core_need:
                return "hit", start
    return "miss", None


def patchtx_locate(sample: Sample) -> tuple[str, int | None]:
    edit = Edit(
        path="synthetic.py",
        search=sample.search,
        replace=sample.replace,
        expect_sha=sample.expect_sha,
        hint_line=sample.hint,
    )
    if sample.expect_sha and sha16(sample.text) != sample.expect_sha:
        return "stale", None
    res = Matcher().locate(sample.text, edit)
    if not res.ok:
        return res.status, None
    return "hit", res.start


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------

BUCKETS = [
    ("clean", "一字不差"),
    ("trailing", "行尾多空格"),
    ("indent", "整块平移缩进"),
    ("mutate", "改了一个标识符"),
    ("drop", "抄漏一行"),
    ("dup", "前面多了一段一模一样的"),
    ("stale", "文件已被别人改过"),
]


def main() -> int:
    source = make_source()
    rng = random.Random(SEED + 1)
    picks = rng.sample(blocks_of(source), PER_BUCKET)
    matcher = Matcher()

    rows = []
    timings: list[float] = []
    for bucket, label in BUCKETS:
        stats = {"direct": [0, 0, 0], "fuzz": [0, 0, 0], "patchtx": [0, 0, 0]}  # 对/错/拒
        for start, chunk in picks:
            sample = inject(bucket, chunk, source, start, rng)
            for name, fn in (("direct", direct), ("fuzz", fuzz), ("patchtx", lambda s: patchtx_locate(s))):
                t0 = time.perf_counter()
                if name == "patchtx":
                    verdict, where = patchtx_locate(sample)
                    timings.append((time.perf_counter() - t0) * 1000)
                else:
                    verdict, where = fn(sample)
                if where is None:
                    stats[name][2] += 1
                elif where == sample.true_start:
                    stats[name][0] += 1
                else:
                    stats[name][1] += 1
        rows.append((label, stats))

    print("=" * 88)
    print(f"合成台架：{len(BUCKETS)} 种漂移 × {PER_BUCKET} 个样本 = {len(BUCKETS) * PER_BUCKET} 次定位")
    print(f"语料：{len(source.splitlines())} 行 / {source.count('def ')} 个函数，块长 {BLOCK_LINES} 行")
    print("=" * 88)
    head = f"{'漂移类型':<22}{'直接替换':>16}{'fuzz=2':>16}{'patchtx':>16}"
    print(head)
    print("-" * 88)
    print(f"{'':<22}{'对 / 错 / 拒':>16}{'对 / 错 / 拒':>16}{'对 / 错 / 拒':>16}")
    print("-" * 88)
    totals = {"direct": [0, 0, 0], "fuzz": [0, 0, 0], "patchtx": [0, 0, 0]}
    for label, stats in rows:
        cells = []
        for name in ("direct", "fuzz", "patchtx"):
            ok, bad, miss = stats[name]
            cells.append(f"{ok:>3} /{bad:>3} /{miss:>3}")
            totals[name][0] += ok
            totals[name][1] += bad
            totals[name][2] += miss
        print(f"{label:<22}" + "".join(f"{c:>16}" for c in cells))
    print("-" * 88)
    print(f"{'合计':<22}" + "".join(
        f"{str(totals[n][0]) + '/' + str(totals[n][1]) + '/' + str(totals[n][2]):>16}"
        for n in ("direct", "fuzz", "patchtx")
    ))
    total = len(BUCKETS) * PER_BUCKET
    hit_buckets = ["clean", "trailing", "indent", "mutate"]
    reject_buckets = ["drop", "dup", "stale"]
    n_hit = len(hit_buckets) * PER_BUCKET
    n_rej = len(reject_buckets) * PER_BUCKET

    per = {b: st for (b, _), (_, st) in zip(BUCKETS, rows)}
    def m(name, idx, buckets):
        return sum(per[b][name][idx] for b in buckets)

    print()
    print(f"{'':<12}{'落点正确率':>14}{'该拒即拒':>12}{'错位':>8}")
    print("-" * 48)
    for name in ("direct", "fuzz", "patchtx"):
        hit = m(name, 0, hit_buckets)
        rej = m(name, 2, reject_buckets)
        bad = m(name, 1, hit_buckets) + m(name, 1, reject_buckets)
        print(f"{name:<12}{f'{hit}/{n_hit}':>14}{f'{rej}/{n_rej}':>12}{bad:>8}")
    print("-" * 48)
    print("  落点正确率：只统计「本来就该改对」的 4 个桶（clean/trailing/indent/mutate）")
    print("  该拒即拒  ：只统计「必须拒绝」的 3 个桶（drop/dup/stale）")
    print("  错位      ：落了盘但落在错误位置——不报错、能编译、测试未必红，最贵的一种")
    print()
    print("  注：dup 桶里 direct 与 fuzz 各错位 40 次，都是改到了另一段一模一样的代码上；")
    print("      stale 桶里 direct 与 fuzz 都能改「对」位置，但它们是在一份已经过期、")
    print("      被别人改过的文件上动刀——这次运气好位置没变，下次不一定。")

    timings.sort()
    print()
    print(f"patchtx 单次定位：均值 {sum(timings) / len(timings):.3f} ms，"
          f"p95 {timings[int(len(timings) * 0.95)]:.3f} ms，最慢 {timings[-1]:.3f} ms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
