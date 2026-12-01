"""golive-gate: agent eval cases, checks and go-live gates in one command."""

__version__ = "0.2.0"

from .agents import Cassette, cassette_agent, http_agent  # noqa: E402
from .analysis import ablate, diff  # noqa: E402
from .cases import Case, load_cases  # noqa: E402
from .checks import FAIL, NA, PASS, Check, CheckSet, Verdict  # noqa: E402
from .gates import GO, NO_GO, PARTIAL, Gate, GateResult, Rule, evaluate  # noqa: E402
from .importer import Scrubber, import_logs  # noqa: E402
from .judge import ClaudeJudge, JudgeReply, judge_check, parse_verdict  # noqa: E402
from .release import BLOCK, HOLD, SHIP, ReleaseResult, ReleaseRules, compare  # noqa: E402
from .replay import Tape, ToolCall, off_script_check  # noqa: E402
from .runner import CaseRun, Response, RunResult, run_eval  # noqa: E402

__all__ = [
    "BLOCK",
    "Cassette",
    "HOLD",
    "ReleaseResult",
    "ReleaseRules",
    "SHIP",
    "Scrubber",
    "Tape",
    "ToolCall",
    "cassette_agent",
    "compare",
    "import_logs",
    "off_script_check",
    "Case",
    "CaseRun",
    "ClaudeJudge",
    "JudgeReply",
    "Check",
    "CheckSet",
    "FAIL",
    "GO",
    "Gate",
    "GateResult",
    "NA",
    "NO_GO",
    "PARTIAL",
    "PASS",
    "Response",
    "Rule",
    "RunResult",
    "Verdict",
    "__version__",
    "ablate",
    "diff",
    "evaluate",
    "http_agent",
    "judge_check",
    "parse_verdict",
    "load_cases",
    "run_eval",
]
