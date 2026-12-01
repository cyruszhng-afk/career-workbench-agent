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

    def complete(self, messages, *, json_mode=False):
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": 6000 if json_mode else 16,
        }
        if json_mode:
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
            text = result["choices"][0]["message"]["content"]
            if not isinstance(text, str) or not text.strip():
                raise ValueError
            return text
        except urllib.error.HTTPError as exc:
            messages = {
                400: "模型接口不接受本次请求，请检查 JSON 模式支持情况，并尝试缩减材料。",
                401: "模型接口鉴权失败，请检查 API Key。",
                403: "模型接口拒绝访问，请检查密钥权限和模型可用性。",
                404: "模型接口或模型不存在，请检查 Base URL 和模型名称。",
                429: "模型接口额度不足或请求过多，请检查账户后重试。",
            }
            exc.close()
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
        """One generation plus at most two reflection attempts. Never persist failures."""
        conversation = [dict(message) for message in messages]
        for attempt in range(3):
            text = self.complete(conversation, json_mode=True)
            cleaned = re.sub(
                r"^```(?:json)?\s*\n?(.*?)\n?```\s*$", r"\1", text.strip(), flags=re.DOTALL
            )
            try:
                output = output_model.model_validate_json(cleaned)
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
                errors = verify_tailoring_guardrails(output, valid_facts)
                if not errors:
                    return output
            except ValidationError as exc:
                errors = [f"{e['loc']}: {e['type']}" for e in exc.errors()][:30]
            if attempt == 2:
                raise UserError(
                    "模型经两次修正仍未通过结构或事实引用校验。正文未修改，请重试或调整指令。", 502
                )
            conversation.extend(
                [
                    {"role": "assistant", "content": text[:100000]},
                    {
                        "role": "user",
                        "content": "前置校验失败："
                        + json.dumps(errors, ensure_ascii=False)
                        + "。请遵守系统 Schema 和 allowed_facts，修正后返回完整 JSON。"
                        "事实编号只能出现在结构化引用中，正文须与要点一致，不得补造事实。",
                    },
                ]
            )


def test_connection(base_url, api_key, model):
    client = LLMClient(base_url, api_key, model)
    started = time.perf_counter()
    client.complete([{"role": "user", "content": "Reply with OK."}])
    return {"ok": True, "model": model, "latency_ms": round((time.perf_counter() - started) * 1000)}
