# patchtx

**给会改代码的 Agent，加一层事务化的补丁应用器。**

零依赖，纯标准库。173 个测试。

```python
from patchtx import Transaction, parse_patch

patch = parse_patch(model_output)        # SEARCH/REPLACE 或 unified diff，自动识别
result = Transaction("/path/to/repo").run(patch)

print(result.status)                     # COMMITTED / REJECTED / ROLLED_BACK / DUPLICATE
print(result.written)                    # ['app/validators.py']
```

---

## 它解决的问题

一个会改代码的 Agent，最贵的失败不是「写错一行」，而是这三种：

| 事故 | 直接 `str.replace` 的后果 |
| --- | --- |
| 补丁里三个文件，第三个对不上 | 前两个文件已经落盘，仓库半新半旧 |
| 想把 `restore()` 的防御代码改一下，文件里同样的三行有 3 处 | 改到了 `get_ticket()`，全站查工单逻辑被换掉，测试还是绿的 |
| 模型数错了行号（它几乎总是错） | 改到隔壁函数里，语法过、能编译、diff 里看不出异常 |
| 少写一个冒号 | 坏代码已经写进文件，整个模块 import 不了 |
| 重试把同一份补丁又发一次 | 在已改过的文件上二次替换，或者报「原文找不到」 |

这五种情况的共同点：**都不报错。**

`patchtx` 的做法是把「改代码」从一个字符串替换动作，变成一次事务：
定位 → 校验 → 原子提交 → 回读核对，任何一步不过就整体退回，磁盘一个字不动。

---

## 四条设计原则

**1. 行号不可信，内容才是锚。**
统一 diff 里的 `@@ -10,4 +10,5 @@` 是模型数出来的，它数错是常态。行号只进 `hint_line`，只用于「空搜索块该插在哪」和报表，不参与定位。

**2. 四道归一化，能宽就宽，宽到不行就拒绝。**
`exact` → `trailing`（行尾空白）→ `indent`（整块平移缩进）→ `fuzzy`（逐行相似度）。
前两道几乎零成本；第三道专治「模型把函数体从 4 空格抄成 2 空格」；第四道容忍改了一个标识符。

**3. 模糊匹配必须两端锚定。**
只比整体相似度会「滑一行」：窗口整体很像，但落点错了位，替换完结构就散架。所以首行和末行都要对得上，否则这一处候选直接作废。

**4. 同分就拒绝。**
同一段内容出现两次以上，且模型没说第几处 → 拒绝，并在错误信息里把候选行号全列出来，让上游补上下文或给 `occurrence`。
**不用行号提示来消歧**——行号恰恰是在那个过期版本里数出来的，越用它越容易凑错。

---

## 事务状态机

```
plan 失败（定位/冲突/路径越界/基线过期）   →  REJECTED     磁盘零改动
闸门有 ERROR（语法/JSON/冲突标记）        →  REJECTED     磁盘零改动
提交中途异常                            →  ROLLED_BACK  已写部分全部退回
回读 sha 与日志不符                      →  ROLLED_BACK
全部通过                                →  COMMITTED
```

落盘方式：先写同目录临时文件再 `os.replace`（原子替换），原文件备份到 `.patchtx/journal/<txid>/`，回滚按日志逐条还原。

---

## 实测数字

### 21 个真实形态的补丁，两种打法

`python3 demo.py`，每个场景在 `demo_repo/` 的独立副本上跑：

| 指标 | 直接 `str.replace` | patchtx |
| --- | --- | --- |
| 该拒绝的 10 个场景里，磁盘被动过 | 6 / 10 | **0 / 10** |
| 该成功的 10 个场景里，真的改对 | 7 / 10 | **10 / 10** |
| 改错位置（想改 B 却改了 A） | 3 | **0** |
| 把仓库写坏（编译不过） | 2 | **0** |
| 重复投递是否会二次生效 | 会 | **不会** |

21 个补丁合计 19.6 ms，平均 0.93 ms/个。

### 280 次定位：7 种漂移 × 40 个样本

`python3 bench.py`，604 行 / 60 个函数的合成语料：

| 漂移类型 | 直接替换 | fuzz=2 | patchtx |
| --- | --- | --- | --- |
| 一字不差 | 对 40 | 对 40 | 对 40 |
| 行尾多空格 | 拒 40 | 对 40 | 对 40 |
| 整块平移缩进 | 拒 40 | 拒 40 | 对 40 |
| 改了一个字面量 | 拒 40 | 对 40 | 对 40 |
| 抄漏一行 | 拒 40 | 拒 40 | 拒 40 |
| 前面多了一段一模一样的 | **错 40** | **错 40** | 拒 40 |
| 文件已被别人改过 | 对 40 | 对 40 | 拒 40 |

| 指标 | 直接替换 | fuzz=2 | patchtx |
| --- | --- | --- | --- |
| 落点正确率（该改对的 4 桶） | 40/160 | 120/160 | **160/160** |
| 该拒即拒（必须拒的 3 桶） | 40/120 | 40/120 | **120/120** |
| 错位（落了盘但落错地方） | 40 | 40 | **0** |

单次定位：均值 0.17 ms，p95 0.41 ms。

---

## 明确的短板

这几件事 `patchtx` **故意不做**，因为做了就得猜，猜错比拒绝贵：

1. **行数不一致的搜索块一律拒绝。** 模型抄漏一行、或多带一行注释，都会被拒。不做结构重排猜测。
2. **同分不猜。** 重复代码块必须由上游给 `occurrence`（0 起）或补上下文。
3. **不做语义校验。** 它只保证「改在你说的地方」「改完还能编译」，不保证改的逻辑是对的。逻辑交给测试。
4. **不做跨提交锁。** 并发安全靠 `expect_sha`：文件被别人改过，补丁就过期，拒绝。

---

## 安装与自测

```bash
git clone https://github.com/zhoubiao188/patchtx
cd patchtx
python3 -m pytest            # 173 passed
python3 demo.py              # 21 个场景的对照表
python3 bench.py             # 280 次定位的分桶统计
```

要求 Python 3.10+（用了 `int | None` 这种写法），无任何第三方运行时依赖；测试只依赖 pytest。

---

## API

```python
from patchtx import Transaction, Patch, Edit, parse_patch

# 1) 从模型输出解析（自动识别两种格式，剥掉 ``` 围栏）
patch = parse_patch(text)                       # -> Patch
patch = parse_patch(text, default_path="a.py")  # 模型没写路径时的兜底

# 2) 手工构造
patch = Patch.of(
    Edit("app/a.py", search="old", replace="new",
         occurrence=None,        # 同名块出现多次时指定第几处（0 起）
         expect_sha="a1b2c3d4e5f6",  # 你读到的那一版，用于发现基线过期
         hint_line=42),          # 可选，不参与定位
)

# 3) 预演（不碰磁盘）
tx = Transaction("/path/to/repo", ledger={})
plan = tx.dry_run(patch)
print(plan.ok, plan.stats["by_strategy"])       # {'exact': 1}

# 4) 执行
result = tx.run(patch)
result.status      # Status.COMMITTED
result.written     # ['app/a.py']
result.findings    # [Finding(...)]，每一条都带路径、错误码、能读懂的说明
result.stats       # {'files': 1, 'delta_lines': 2, 'elapsed_ms': 0.9, ...}

# 5) 自定义闸门
from patchtx.gates import Gate, default_gates

def no_todo(staged, original):
    from patchtx.model import Finding, Level
    return [Finding(Level.WARN, "todo", "残留 TODO", p)
            for p, t in staged.items() if "TODO" in t]

tx = Transaction("/path/to/repo", gates=default_gates() + [Gate("todo", no_todo)])
```

`ledger` 是幂等表：把同一个 dict 传给同一个 `Transaction`，第二次投递同一份补丁会返回 `DUPLICATE`，不会二次落盘。

---

## 结构

```
patchtx/
  model.py     Edit / Resolution / Plan / Result / JournalEntry
  parse.py     SEARCH-REPLACE 与 unified diff 的解析与归一
  match.py     四道归一化 + 两端锚定 + 同分拒绝
  overlay.py   叠加文件系统：只读 → 暂存 → 原子提交 → 回滚
  apply.py     多个 hunk 的合并（自下而上）、冲突与重复检测
  gates.py     落盘前的确定性校验
  txn.py       状态机
  report.py    给人和给 Agent 看同一份结论
```

`demo_repo/` 是一个 300 行的工单系统，专门用来挨打；`demo.py` 是 21 个场景的剧本，`bench.py` 是分桶统计。

## License

MIT
