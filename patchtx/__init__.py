"""patchtx —— 给会改代码的 Agent 加一层「事务化的补丁应用器」。

核心主张：**行号不可信，内容才是锚；拒绝也要比错改好；要么全部生效，要么一个字都不写。**
"""

from patchtx.model import Edit, Finding, JournalEntry, Level, Patch, Plan, Resolution, Result, Status
from patchtx.parse import parse_patch, parse_search_replace, parse_unified_diff
from patchtx.match import Matcher, normalize_lines, strip_indent
from patchtx.overlay import Overlay, TreeChanged
from patchtx.apply import apply_edits, plan_patch
from patchtx.gates import default_gates, Gate
from patchtx.txn import Transaction
from patchtx.report import render_diff, render_plan, render_result, summarize

__all__ = [
    "Edit", "Finding", "JournalEntry", "Level", "Patch", "Plan", "Resolution", "Result", "Status",
    "parse_patch", "parse_search_replace", "parse_unified_diff",
    "Matcher", "normalize_lines", "strip_indent",
    "Overlay", "TreeChanged",
    "apply_edits", "plan_patch",
    "default_gates", "Gate",
    "Transaction",
    "render_diff", "render_plan", "render_result", "summarize",
]

__version__ = "0.1.0"
