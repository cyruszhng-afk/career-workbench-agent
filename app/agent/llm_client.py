"""Bounded OpenAI-compatible JSON calls using only the Python standard library."""

import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from pydantic import ValidationError

from app.agent.evaluator import sanitize_markdown_formatting, verify_tailoring_guardrails
from app.agent.harness import ToolCallUnsupportedError, run_agent_loop
from app.agent.schemas import ExperienceIntakeOutput, ResumeTailoringOutput, SkillGapItem
from app.services import UserError

MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MISSING_KEY = "请先在左侧「设置与个人档案」中配置大模型 API Key。"


def validate_base_url(value):
    try:
        url = urllib.parse.urlsplit(value.strip())
        valid = url.scheme == "https" or (
            url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
        )
        if (
            not valid
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or any(ch.isspace() for ch in value)
        ):
            raise ValueError
        _ = url.port
    except ValueError:
        raise UserError(
            "接口地址需为 HTTPS URL（本机调试可用 HTTP），且不能含账号、查询参数或片段。"
        ) from None
    return value.strip().rstrip("/")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward the Bearer credential to a redirected host.
        return None


class LLMClient:
    def __init__(self, base_url, api_key, model):
        if not api_key.strip():
            raise UserError(MISSING_KEY)
        if any(ord(ch) < 33 or ord(ch) > 126 for ch in api_key):
            raise UserError("API Key 含无效字符，请检查粘贴内容。")
        self.base_url = validate_base_url(base_url)
        self.api_key = api_key
        self.model = model
        self.last_trace: dict | None = None
        self._agent_config: dict | None = None

    def configure_agent(
        self,
        *,
        tools=None,
        max_steps: int = 6,
        kind: str = "tailor",
        context_audit: dict | None = None,
        on_event=None,
        material_index=None,
    ):
        self._agent_config = {
            "tools": tools,
            "max_steps": max_steps,
            "kind": kind,
            "context_audit": context_audit,
            "on_event": on_event,
            "material_index": material_index,
        }

    def complete(
        self,
        messages,
        *,
        json_mode=False,
        tools=None,
        tool_choice=None,
        return_message=False,
    ):
        use_tools = bool(tools) and tool_choice != "none"
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": 6000 if (json_mode or use_tools or return_message) else 16,
        }
        if use_tools:
            payload["tools"] = tools
            if tool_choice is not None:
                payload["tool_choice"] = tool_choice
        elif json_mode:
            payload["response_format"] = {"type": "json_object"}
        request = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.build_opener(NoRedirect).open(request, timeout=45) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise UserError("模型响应过长，请缩减材料后重试。", 502)
            result = json.loads(body)
            message = result["choices"][0]["message"]
            content = message.get("content")
            tool_calls = message.get("tool_calls") or []
            if return_message:
                has_text = isinstance(content, str) and bool(content.strip())
                has_calls = isinstance(tool_calls, list) and bool(tool_calls)
                if not has_text and not has_calls:
                    raise ValueError
                return {
                    "role": "assistant",
                    "content": content if isinstance(content, str) else "",
                    "tool_calls": tool_calls if isinstance(tool_calls, list) else [],
                }
            if not isinstance(content, str) or not content.strip():
                raise ValueError
            return content
        except urllib.error.HTTPError as exc:
            messages = {
                400: "模型接口不接受本次请求，请检查 JSON 模式支持情况，并尝试缩减材料。",
                401: "模型接口鉴权失败，请检查 API Key。",
                403: "模型接口拒绝访问，请检查密钥权限和模型可用性。",
                404: "模型接口或模型不存在，请检查 Base URL 和模型名称。",
                429: "模型接口额度不足或请求过多，请检查账户后重试。",
            }
            exc.close()
            if exc.code == 400 and use_tools:
                raise ToolCallUnsupportedError(messages[400], 502) from None
            raise UserError(
                messages.get(exc.code, "模型接口请求失败，请检查接口配置后重试。"), 502
            ) from None
        except (TimeoutError, urllib.error.URLError, OSError, http.client.HTTPException):
            raise UserError("连接模型接口超时或网络不可用，请检查地址后重试。", 502) from None
        except (ValueError, KeyError, IndexError, TypeError):
            raise UserError(
                "模型接口返回了无法识别的响应，请检查兼容接口和模型名称。", 502
            ) from None

    def intake(self, messages):
        conversation = [dict(message) for message in messages]
        for attempt in range(2):
            text = self.complete(conversation, json_mode=True)
            cleaned = re.sub(
                r"^```(?:json)?\s*\n?(.*?)\n?```\s*$", r"\1", text.strip(), flags=re.DOTALL
            )
            try:
                return ExperienceIntakeOutput.model_validate_json(cleaned)
            except ValidationError as exc:
                if attempt:
                    raise UserError(
                        "模型连续两次未返回有效的 STAR 结构。正文未修改，请重试或更换模型。", 502
                    ) from None
                # Validation feedback excludes source values and never contains credentials.
                errors = [{"loc": e["loc"], "type": e["type"]} for e in exc.errors()]
                conversation.extend(
                    [
                        {"role": "assistant", "content": text[:60000]},
                        {
                            "role": "user",
                            "content": "上次输出校验失败："
                            + json.dumps(errors, ensure_ascii=False)
                            + "。请按系统中的 JSON Schema 修复，仅返回完整 JSON，包含四段 STAR 和最多 0～2 个高价值追问；若信息已足够或处于补充融合阶段，追问必须为空。",
                        },
                    ]
                )

    def generate_guarded(self, messages, output_model, valid_facts):
        """Bounded tool-calling loop plus mandatory server-side Hard Gate (<=2 repair retries)."""
        config = self._agent_config or {}
        self._agent_config = None

        def transform(output):
            if isinstance(output, ResumeTailoringOutput):
                output.full_resume_markdown = sanitize_markdown_formatting(
                    output.full_resume_markdown
                )
                sections = output.tailored_experiences
                if not output.skill_gaps:
                    output.skill_gaps = [
                        SkillGapItem(
                            missing_skill=gap.requirement[:200],
                            jd_requirement=gap.requirement,
                            transferable_hint=gap.action_hint
                            or "核对真实的可迁移经验，面试时如实说明。",
                        )
                        for gap in output.jd_gap_matrix
                        if gap.status == "true_gap"
                    ]
            else:
                output.markdown_block = sanitize_markdown_formatting(output.markdown_block)
                sections = [output]
            for section in sections:
                for bullet in section.bullets:
                    bullet.bullet_text = sanitize_markdown_formatting(bullet.bullet_text)
            return output

        output, _trace = run_agent_loop(
            llm=self,
            messages=messages,
            output_model=output_model,
            hard_gate_validator=lambda out: verify_tailoring_guardrails(out, valid_facts),
            post_parse_transform=transform,
            tools=config.get("tools"),
            max_steps=config.get("max_steps", 6),
            kind=config.get("kind", "tailor"),
            context_audit=config.get("context_audit"),
            on_event=config.get("on_event"),
            material_index=config.get("material_index"),
            hard_gate_checks=[
                "Pydantic 严格 Schema 契约",
                "Markdown 粗体格式自愈",
                "事实编号归属与无泄漏校验",
                "正文要点一致性与缝合句拦截",
            ],
        )
        return output


def test_connection(base_url, api_key, model):
    client = LLMClient(base_url, api_key, model)
    started = time.perf_counter()
    client.complete([{"role": "user", "content": "Reply with OK."}])
    return {"ok": True, "model": model, "latency_ms": round((time.perf_counter() - started) * 1000)}
