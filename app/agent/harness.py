"""Bounded Agent execution loop with tool calls, max_steps circuit breaker, Hard Gate, and Trace."""

import json
import re
import time
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import ValidationError

from app.errors import UserError

KIND_LABELS = {
    "discovery": "JD 深挖诊断",
    "tailor": "简历定制闭环",
    "rewrite": "单段局部重写",
}
MAX_TOOL_CALLS_PER_TURN = 4


class ToolCallUnsupportedError(UserError):
    """Raised when an OpenAI-compatible provider rejects the `tools` parameter with HTTP 400."""


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def sanitize_preview(value, *, max_str: int = 280, max_items: int = 6, depth: int = 0):
    """Produce a compact, log-safe preview without dumping huge documents or sensitive payloads."""
    if depth >= 4:
        return "…"
    if isinstance(value, str):
        if len(value) <= max_str:
            return value
        return f"{value[:max_str]}…（共 {len(value)} 字）"
    if isinstance(value, dict):
        result = {}
        for index, (k, v) in enumerate(value.items()):
            if index >= 12:
                result["…"] = f"其余 {len(value) - 12} 项已省略"
                break
            key = str(k)
            if "api_key" in key.casefold() or "authorization" in key.casefold():
                result[key] = "[REDACTED]"
            else:
                result[key] = sanitize_preview(
                    v, max_str=max_str, max_items=max_items, depth=depth + 1
                )
        return result
    if isinstance(value, list):
        items = [
            sanitize_preview(item, max_str=max_str, max_items=max_items, depth=depth + 1)
            for item in value[:max_items]
        ]
        if len(value) > max_items:
            items.append(f"…（共 {len(value)} 项）")
        return items
    return value


def _summarize_tool_result(tool_name: str, result: dict) -> tuple[str, str]:
    if not isinstance(result, dict):
        return "ok", "工具已返回结果。"
    if result.get("error"):
        return "warning", str(result["error"])[:180]
    if tool_name == "search_raw_materials":
        hits = result.get("hits") or []
        if not hits:
            return "ok", result.get("note") or "未检索到匹配片段。"
        files = "、".join(dict.fromkeys(h["filename"] for h in hits))
        return "ok", f"命中 {len(hits)} 处片段（{files}）。"
    if tool_name == "read_material_chunk":
        return (
            "ok",
            f"读取 {result.get('filename', '材料')} "
            f"[{result.get('start_char', 0)}:{result.get('end_char', 0)}]。",
        )
    if tool_name == "check_page_layout":
        pages = result.get("page_count")
        chars = result.get("visible_chars", 0)
        if result.get("fits_single_page"):
            return "ok", f"预检通过：恰好 1 页 A4（约 {chars} 字）。"
        return "warning", f"检测到超页：共 {pages} 页（约 {chars} 字），建议精简。"
    if tool_name == "inspect_resume_quality":
        if result.get("passed"):
            return "ok", f"质量巡检通过（关键词覆盖 {result.get('jd_keyword_coverage', '0/0')}）。"
        flags = []
        if result.get("cliches_found"):
            flags.append(f"套话 {len(result['cliches_found'])} 处")
        if result.get("low_value_phrases_found"):
            flags.append(f"学生腔 {len(result['low_value_phrases_found'])} 处")
        if result.get("mixed_admin_tech_bullets"):
            flags.append(f"缝合句 {len(result['mixed_admin_tech_bullets'])} 处")
        if result.get("overbold_bullets"):
            flags.append(f"过度加粗 {len(result['overbold_bullets'])} 处")
        if result.get("unregistered_numbers"):
            flags.append(f"未登记数字 {len(result['unregistered_numbers'])} 处")
        return "warning", "发现待优化项：" + ("、".join(flags) or "请检查结构") + "。"
    if tool_name == "verify_fact_citations":
        if result.get("passed"):
            return "ok", "溯源与数字预检通过。"
        count = len(result.get("guardrail_errors") or []) + len(result.get("schema_errors") or [])
        return "warning", f"溯源预检发现 {count} 项结构/引用问题。"
    return "ok", "工具调用完成。"


def run_agent_loop(
    *,
    llm,
    messages: list[dict],
    output_model,
    hard_gate_validator,
    post_parse_transform=None,
    pre_gate_nudge=None,
    tools=None,
    max_steps: int = 6,
    kind: str = "tailor",
    context_audit: dict | None = None,
    failure_message: str = "模型经两次修正仍未通过结构或事实引用校验。正文未修改，请重试或调整指令。",
    hard_gate_checks: list[str] | None = None,
    on_event=None,
    material_index=None,
):
    """Run a bounded tool-calling loop followed by a mandatory server-side Hard Gate."""
    started_perf = time.perf_counter()
    started_at = _now_iso()
    conversation = [dict(m) for m in messages]
    audit = dict(context_audit or {})
    audit.setdefault("credentials_isolated", True)
    steps: list[dict] = []
    tool_calls_by_name: dict[str, int] = {}
    tool_protocol_fallback = False
    tool_step = 0
    nudge_count = 0
    gate_repairs = 0
    gate_attempts = 0
    gate_errors: list[str] = []
    active_tools = tools.schemas() if (tools is not None and tools.schemas()) else None
    max_steps = max(1, int(max_steps))

    def emit(event: dict):
        if on_event is not None:
            on_event(event)

    def record_step(
        *,
        phase: str,
        title: str,
        status: str,
        summary: str,
        duration_ms: int = 0,
        tool_name: str | None = None,
        args_preview=None,
        result_preview=None,
        progress_step: int | None = None,
    ):
        entry = {
            "index": len(steps) + 1,
            "phase": phase,
            "title": title,
            "tool_name": tool_name,
            "status": status,
            "duration_ms": duration_ms,
            "summary": summary,
            "args_preview": sanitize_preview(args_preview) if args_preview is not None else None,
            "result_preview": (
                sanitize_preview(result_preview) if result_preview is not None else None
            ),
        }
        steps.append(entry)
        emit(
            {
                "type": "step",
                "trace_step": entry,
                "progress": {
                    "current": progress_step
                    if progress_step is not None
                    else min(tool_step + 1, max_steps),
                    "max": max_steps,
                    "label": title,
                    "summary": summary,
                },
            }
        )
        return entry

    def build_trace(*, gate_passed: bool) -> dict:
        if material_index is not None:
            audit["retrieved_chars"] = material_index.retrieved_chars
            total_raw = audit.get("total_raw_material_chars") or 0
            if total_raw > 0:
                saved = max(0.0, 1.0 - min(total_raw, material_index.retrieved_chars) / total_raw)
                audit["saved_ratio_pct"] = round(saved * 100, 1)
        return {
            "run_id": uuid4().hex[:12],
            "kind": kind,
            "kind_label": KIND_LABELS.get(kind, kind),
            "model": getattr(llm, "model", ""),
            "started_at": started_at,
            "finished_at": _now_iso(),
            "duration_ms": round((time.perf_counter() - started_perf) * 1000),
            "max_steps": max_steps,
            "steps_used": min(max_steps, tool_step + 1),
            "tool_calls_count": sum(tool_calls_by_name.values()),
            "tool_protocol_fallback": tool_protocol_fallback,
            "context_audit": audit,
            "hard_gate": {
                "passed": gate_passed,
                "attempts": gate_attempts,
                "repaired": gate_passed and gate_repairs > 0,
                "checks": hard_gate_checks
                or ["Pydantic 严格契约校验", "Markdown 格式自愈", "事实引用与主题一致门禁"],
                "errors": gate_errors[:10],
            },
            "steps": steps,
        }

    scope_parts = [f"已选经历 {audit.get('selected_experience_count', 0)} 段"]
    if audit.get("excluded_experience_count"):
        scope_parts.append(f"物理隔离未选经历 {audit['excluded_experience_count']} 段")
    if audit.get("available_material_count"):
        scope_parts.append(
            f"挂载原始材料 {audit['available_material_count']} 份"
            f"（共 {audit.get('total_raw_material_chars', 0):,} 字，按需检索不盲灌）"
        )
    elif kind == "discovery":
        scope_parts.append("所选经历未挂载原始附件（将直接基于原子事实比对 JD）")
    scope_parts.append("API Key 物理隔离")
    record_step(
        phase="context",
        title="上下文装配与安全隔离",
        status="ok",
        summary=" · ".join(scope_parts),
        progress_step=1,
    )

    while True:
        use_tools = bool(active_tools) and tool_step < max_steps - 1 and gate_repairs == 0
        emit(
            {
                "type": "progress",
                "progress": {
                    "current": min(tool_step + 1, max_steps),
                    "max": max_steps,
                    "label": (
                        f"服务端门禁触发自动修正（第 {gate_repairs}/2 次）…"
                        if gate_repairs > 0
                        else (
                            f"Agent 推理与工具决策（第 {tool_step + 1}/{max_steps} 步）…"
                            if use_tools
                            else "生成最终结构化结果…"
                        )
                    ),
                },
            }
        )
        turn_start = time.perf_counter()
        try:
            reply = llm.complete(
                conversation,
                json_mode=not use_tools,
                tools=active_tools if use_tools else None,
                return_message=True,
            )
        except ToolCallUnsupportedError:
            active_tools = None
            tool_protocol_fallback = True
            record_step(
                phase="fallback",
                title="工具协议降级兼容",
                status="warning",
                summary="当前模型接口不支持原生 Function Calling，已自动切换为结构化 JSON + 服务端 Hard Gate 校验。",
                duration_ms=round((time.perf_counter() - turn_start) * 1000),
            )
            reply = llm.complete(conversation, json_mode=True, return_message=True)

        turn_ms = round((time.perf_counter() - turn_start) * 1000)
        if isinstance(reply, str):
            msg = {"role": "assistant", "content": reply, "tool_calls": []}
        else:
            msg = {
                "role": "assistant",
                "content": reply.get("content") or "",
                "tool_calls": reply.get("tool_calls") or [],
            }

        raw_calls = msg["tool_calls"] if (use_tools and tools is not None) else []
        if raw_calls:
            tool_step += 1
            thought = msg["content"].strip()
            if thought:
                record_step(
                    phase="thought",
                    title=f"步骤 {tool_step} · 思考摘要",
                    status="ok",
                    summary=thought[:220] + ("…" if len(thought) > 220 else ""),
                    duration_ms=turn_ms,
                )
            bounded_calls = raw_calls[:MAX_TOOL_CALLS_PER_TURN]
            conversation.append(
                {
                    "role": "assistant",
                    "content": msg["content"] or None,
                    "tool_calls": bounded_calls,
                }
            )
            for idx, call in enumerate(bounded_calls):
                fn = call.get("function") or {}
                tool_name = str(fn.get("name") or "")
                call_id = str(call.get("id") or f"call_{tool_step}_{idx}")
                raw_args = fn.get("arguments")
                if isinstance(raw_args, dict):
                    parsed_args = raw_args
                else:
                    try:
                        parsed_args = json.loads(raw_args or "{}")
                    except (TypeError, ValueError):
                        parsed_args = {"_raw_parse_error": str(raw_args)[:200]}
                label = tools.label_for(tool_name)
                emit(
                    {
                        "type": "progress",
                        "progress": {
                            "current": min(tool_step + 1, max_steps),
                            "max": max_steps,
                            "label": f"执行工具：{label}…",
                        },
                    }
                )
                exec_start = time.perf_counter()
                obs = (
                    {"error": "工具参数不是有效 JSON 对象，请修正参数后重试。"}
                    if "_raw_parse_error" in parsed_args
                    else tools.execute(tool_name, parsed_args)
                )
                exec_ms = round((time.perf_counter() - exec_start) * 1000)
                tool_calls_by_name[tool_name] = tool_calls_by_name.get(tool_name, 0) + 1
                step_status, step_summary = _summarize_tool_result(tool_name, obs)
                record_step(
                    phase="tool_call",
                    title=f"工具调用 · {label}",
                    tool_name=tool_name,
                    status=step_status,
                    summary=step_summary,
                    duration_ms=exec_ms,
                    args_preview=parsed_args,
                    result_preview=obs,
                )
                conversation.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": json.dumps(obs, ensure_ascii=False),
                    }
                )
            if tool_step >= max_steps - 1:
                record_step(
                    phase="nudge",
                    title="达到步数上限 · 触发强制收口",
                    status="warning",
                    summary=f"已执行 {tool_step}/{max_steps} 步工具循环，下一轮关闭工具并输出最终结构化 JSON。",
                )
                conversation.append(
                    {
                        "role": "user",
                        "content": "已达最大工具调用步数上限，请勿再调用工具，立即综合已有结果返回符合 JSON Schema 的完整最终 JSON。",
                    }
                )
            continue

        text = msg["content"]
        cleaned = re.sub(
            r"^```(?:json)?\s*\n?(.*?)\n?```\s*$", r"\1", text.strip(), flags=re.DOTALL
        )
        gate_attempts += 1
        gate_start = time.perf_counter()
        try:
            output = output_model.model_validate_json(cleaned)
            if post_parse_transform is not None:
                output = post_parse_transform(output)
            if (
                pre_gate_nudge is not None
                and active_tools
                and tool_step < max_steps - 1
                and nudge_count == 0
            ):
                nudge_msg = pre_gate_nudge(output, tool_calls_by_name)
                if nudge_msg:
                    nudge_count += 1
                    tool_step += 1
                    gate_attempts -= 1
                    record_step(
                        phase="nudge",
                        title="检索先行策略拦截",
                        status="warning",
                        summary=nudge_msg,
                        duration_ms=turn_ms,
                    )
                    conversation.extend(
                        [
                            {"role": "assistant", "content": text[:60000]},
                            {"role": "user", "content": nudge_msg},
                        ]
                    )
                    continue
            errors = list(hard_gate_validator(output) or [])
        except ValidationError as exc:
            errors = [f"{e['loc']}: {e['type']}" for e in exc.errors()][:30]
            output = None

        gate_ms = round((time.perf_counter() - gate_start) * 1000)
        if not errors and output is not None:
            gate_errors = []
            record_step(
                phase="hard_gate",
                title="服务端 Hard Gate 校验通过",
                status="ok",
                summary=(
                    f"通过全部服务端强制门禁校验（经 {gate_repairs} 次门禁修正，本次耗时 {turn_ms} ms）。"
                    if gate_repairs
                    else f"通过全部服务端强制门禁校验（一次达标，本次耗时 {turn_ms} ms）。"
                ),
                duration_ms=gate_ms,
                progress_step=max_steps,
            )
            trace = build_trace(gate_passed=True)
            llm.last_trace = trace
            return output, trace

        gate_errors = errors
        retrying = gate_repairs < 2
        record_step(
            phase="hard_gate",
            title="服务端 Hard Gate 拦截" + (" · 触发反思修正" if retrying else " · 熔断中止"),
            status="warning" if retrying else "error",
            summary=f"发现 {len(errors)} 项门禁违规：{'; '.join(errors[:2])}",
            duration_ms=gate_ms,
            result_preview={"errors": errors[:8]},
        )
        if not retrying:
            llm.last_trace = build_trace(gate_passed=False)
            raise UserError(failure_message, 502)

        gate_repairs += 1
        conversation.extend(
            [
                {"role": "assistant", "content": text[:100000]},
                {
                    "role": "user",
                    "content": "前置校验失败："
                    + json.dumps(errors, ensure_ascii=False)
                    + "。请遵守系统 Schema 和事实边界，修正后返回完整 JSON。"
                    "事实编号只能出现在结构化引用中，正文须与要点一致，不得补造事实。",
                },
            ]
        )
