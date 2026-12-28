"""Bounded syntax-only feedback. Never imports or executes generated source."""
import ast
import hashlib

VERSION = "python-syntax-preflight-v1"
MAX_BYTES = 100_000


def inspect_source(code):
    if not isinstance(code, str):
        raise ValueError("Python proposal must be text")
    encoded = code.encode("utf-8")
    report = {
        "kind": "harness_static_preflight", "version": VERSION,
        "executed": False, "executor_receipt": False,
        "source_sha256": hashlib.sha256(encoded).hexdigest(),
        "source_bytes": len(encoded), "accepted": False,
        "scope": "Python syntax only; not runtime, safety, submission or accuracy validation",
    }
    if not 0 < len(encoded) <= MAX_BYTES:
        return {**report, "reason": "Source must contain 1 to 100000 UTF-8 bytes"}
    try:
        tree = ast.parse(code, filename="<agent-proposal>", mode="exec")
        # Compilation also rejects context errors such as top-level return.
        # The resulting code object is discarded, never evaluated.
        compile(tree, "<agent-proposal>", "exec")
    except SyntaxError as exc:
        return {**report, "reason": "Python syntax error",
                "diagnostic": {"message": exc.msg, "line": exc.lineno, "column": exc.offset}}
    except (ValueError, RecursionError, MemoryError) as exc:
        return {**report, "reason": "Static parser could not validate proposal",
                "exception_type": type(exc).__name__}
    return {**report, "accepted": True}
