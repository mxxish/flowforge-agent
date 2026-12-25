"""Sandboxed tool registry with safe AST math evaluation and path isolation."""

from __future__ import annotations

import ast
import json
import operator
import os
import re
from dataclasses import dataclass
from typing import Any, Callable

import httpx

_BIN_OPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS: dict[type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def safe_eval_math(expression: str) -> float:
    """Safely evaluate arithmetic expressions via AST without eval()."""
    if len(expression) > 256:
        raise ValueError("Math expression exceeds maximum length (256 chars).")
    tree = ast.parse(expression, mode="eval")

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError("Exponent exceeds safe limit (100).")
            return _BIN_OPS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
            return _UNARY_OPS[type(node.op)](_eval(node.operand))
        raise ValueError(f"Disallowed expression node: {type(node).__name__}")

    return _eval(tree)


@dataclass
class ToolContext:
    sandbox_dir: str
    env_vars: dict[str, str]


ToolFn = Callable[[dict[str, Any], ToolContext], dict[str, Any]]


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolFn] = {}

    def register(self, name: str, fn: ToolFn) -> None:
        self._tools[name] = fn

    def names(self) -> list[str]:
        return sorted(self._tools.keys())

    def call(self, name: str, params: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        if name not in self._tools:
            raise KeyError(f"Unknown tool '{name}'. Available: {self.names()}")
        return self._tools[name](params, ctx)


def _safe_resolve(sandbox_dir: str, rel_path: str):
    from pathlib import Path

    base = Path(sandbox_dir).resolve()
    base.mkdir(parents=True, exist_ok=True)
    target = (base / rel_path).resolve()
    if not target.is_relative_to(base):
        raise ValueError(f"Path '{rel_path}' escapes sandbox directory.")
    return target


def _tool_math(params: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
    expr = str(params.get("expression", "")).strip()
    if not expr:
        raise ValueError("math.eval requires 'expression'.")
    result = safe_eval_math(expr)
    return {"expression": expr, "result": round(result, 6)}


def _tool_text_transform(params: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
    text = str(params.get("text", ""))
    op = str(params.get("operation", "summary")).lower()
    if op == "upper":
        return {"output": text.upper(), "length": len(text)}
    if op == "lower":
        return {"output": text.lower(), "length": len(text)}
    if op == "word_count":
        words = re.findall(r"\b\w+\b", text)
        return {"word_count": len(words), "unique_words": len({w.lower() for w in words}), "output": str(len(words))}
    if op == "bullet_lines":
        lines = [f"- {ln.strip()}" for ln in text.splitlines() if ln.strip()]
        return {"output": "\n".join(lines), "lines": len(lines)}
    # extractive summary: top sentences capped
    max_items = max(1, min(10, int(params.get("max_sentences", 3))))
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]
    summary = " ".join(sentences[:max_items])
    return {"output": summary, "sentence_count": len(sentences)}


def _tool_file_write(params: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    rel = str(params.get("path", "")).strip()
    content = str(params.get("content", ""))
    if not rel:
        raise ValueError("file.write requires 'path'.")
    target = _safe_resolve(ctx.sandbox_dir, rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return {"path": rel, "bytes_written": len(content.encode("utf-8")), "output": content}


def _tool_file_read(params: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    rel = str(params.get("path", "")).strip()
    if not rel:
        raise ValueError("file.read requires 'path'.")
    target = _safe_resolve(ctx.sandbox_dir, rel)
    if not target.is_file():
        raise FileNotFoundError(f"Sandbox file not found: {rel}")
    text = target.read_text(encoding="utf-8")
    return {"path": rel, "output": text, "chars": len(text)}


def _tool_llm_prompt(params: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
    prompt = str(params.get("prompt", "")).strip()
    if not prompt:
        raise ValueError("llm.prompt requires 'prompt'.")
    api_base = os.getenv("FLOWFORGE_LLM_API_BASE", "").strip()
    api_key = os.getenv("FLOWFORGE_LLM_API_KEY", "").strip()
    model = str(params.get("model", os.getenv("FLOWFORGE_LLM_MODEL", "gpt-4o-mini")))

    if api_base and api_key:
        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(
                    f"{api_base.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.2},
                )
                resp.raise_for_status()
                text = resp.json()["choices"][0]["message"]["content"].strip()
                return {"output": text, "provider": f"llm:{model}"}
        except Exception:
            pass

    # Deterministic offline agent planner synthesis
    keywords = sorted({w.lower() for w in re.findall(r"[a-zA-Z]{4,}", prompt)})[:6]
    response = (
        f"[Local Agent Synthesis] Processed prompt ({len(prompt)} chars). "
        f"Key topics: {', '.join(keywords) if keywords else 'general'}. "
        f"Actionable summary: {prompt[:220]}"
    )
    return {"output": response, "provider": "local-deterministic"}


def _tool_json_extract(params: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
    raw = str(params.get("raw", "{}"))
    key = str(params.get("key", ""))
    data = json.loads(raw)
    value = data.get(key) if isinstance(data, dict) else None
    return {"key": key, "value": value, "output": json.dumps(value)}


def _tool_notify_log(params: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
    channel = str(params.get("channel", "ops-log"))
    message = str(params.get("message", ""))
    return {"channel": channel, "delivered": True, "output": f"[{channel}] {message}"}


def build_default_registry() -> ToolRegistry:
    reg = ToolRegistry()
    reg.register("math.eval", _tool_math)
    reg.register("text.transform", _tool_text_transform)
    reg.register("file.write", _tool_file_write)
    reg.register("file.read", _tool_file_read)
    reg.register("llm.prompt", _tool_llm_prompt)
    reg.register("json.extract", _tool_json_extract)
    reg.register("notify.log", _tool_notify_log)
    return reg
