"""轻量级零外部依赖 OpenAI 兼容多模型客户端（供手册抽取、跨手册审查与多模型评测共享）。"""

from __future__ import annotations

import http.client
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class LlmClientError(RuntimeError):
    """模型调用失败、密钥未配置或 JSON 解析失败时抛出。"""


@dataclass
class LlmConfig:
    base_url: str
    api_key: str
    model: str
    timeout_s: int = 240

    @classmethod
    def from_env(
        cls,
        env_file: Path | None = None,
        model_override: str | None = None,
        base_url_override: str | None = None,
        api_key_override: str | None = None,
    ) -> LlmConfig:
        file_vals: dict[str, str] = {}
        target_env = env_file or (Path.cwd() / ".env")
        if target_env.is_file():
            for raw_line in target_env.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                file_vals[k.strip()] = v.strip().strip('"').strip("'")

        def _get(k: str, default: str = "") -> str:
            return os.environ.get(k) or file_vals.get(k, default)

        base_url = (base_url_override or _get("LLM_BASE_URL", "https://api.deepseek.com/v1")).rstrip("/")
        api_key = api_key_override or _get("LLM_API_KEY", "")
        model = model_override or _get("LLM_MODEL", "deepseek-chat")
        return cls(base_url=base_url, api_key=api_key, model=model)


@dataclass
class LlmResponse:
    content: str
    model: str
    latency_ms: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class LlmClient:
    """支持多厂商模型切换与计时/Token 统计的标准 Chat Completions 客户端。"""

    def __init__(self, config: LlmConfig) -> None:
        if not config.api_key or config.api_key == "your_api_key_here":
            raise LlmClientError("未配置有效的 LLM_API_KEY，请在 .env 文件中设置（或省略 --use-llm 仅使用离线规则抽取）。")
        self.config = config

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.1,
    ) -> tuple[dict[str, Any], LlmResponse]:
        url = f"{self.config.base_url}/chat/completions"
        model_low = self.config.model.lower()
        # 部分推理/多厂商模型（如 deepseek-reasoner、kimi-k2.5、minimax、glm-5）对 response_format 或低 temperature 有限制，做自动兼容与 HTTP 400 降级重试
        is_reasoning_like = any(k in model_low for k in ("reasoner", "r1", "qwq", "kimi", "minimax", "glm-5", "deepseek-v4"))

        def _post(use_json_format: bool, use_temp: bool) -> bytes:
            body: dict[str, Any] = {
                "model": self.config.model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            if use_temp:
                body["temperature"] = temperature
            if use_json_format:
                body["response_format"] = {"type": "json_object"}
            req = urllib.request.Request(
                url=url,
                data=json.dumps(body).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.config.api_key}",
                    "User-Agent": "PinBridge-Agent/0.1.0",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.config.timeout_s) as resp:
                return resp.read()

        t0 = time.perf_counter()
        raw_bytes: bytes | None = None
        last_err: Exception | None = None
        use_json_fmt = not is_reasoning_like
        use_temp = not is_reasoning_like
        for attempt in range(3):
            try:
                raw_bytes = _post(use_json_format=use_json_fmt, use_temp=use_temp)
                break
            except urllib.error.HTTPError as exc:
                err_detail = exc.read().decode("utf-8", errors="replace")[:400]
                if exc.code == 400 and (use_json_fmt or use_temp):
                    use_json_fmt = False
                    use_temp = False
                    last_err = LlmClientError(f"LLM HTTP {exc.code} 错误: {err_detail}")
                    continue
                if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                    last_err = LlmClientError(f"LLM HTTP {exc.code} 错误: {err_detail}")
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise LlmClientError(f"LLM HTTP {exc.code} 错误: {err_detail}") from exc
            except TimeoutError as exc:
                # 超时不重试，避免长思考模型在服务端重复计费
                raise LlmClientError(f"LLM 请求超时 ({self.config.timeout_s}s): {exc}") from exc
            except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
                last_err = exc
                if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError):
                    raise LlmClientError(f"LLM 请求超时 ({self.config.timeout_s}s): {exc}") from exc
                if attempt < 1:
                    time.sleep(1.5)
                    continue
                raise LlmClientError(f"LLM 网络请求失败或中断: {exc}") from exc

        if raw_bytes is None:
            raise LlmClientError(f"LLM 请求未获得响应: {last_err}")

        latency_ms = int((time.perf_counter() - t0) * 1000)
        data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        choices = data.get("choices") or []
        if not choices:
            raise LlmClientError(f"LLM 返回空 choices: {data}")

        msg = choices[0].get("message") or {}
        content = str(msg.get("content") or "").strip()
        usage = data.get("usage") or {}
        meta = LlmResponse(
            content=content,
            model=str(data.get("model") or self.config.model),
            latency_ms=latency_ms,
            prompt_tokens=int(usage.get("prompt_tokens", 0)),
            completion_tokens=int(usage.get("completion_tokens", 0)),
            total_tokens=int(usage.get("total_tokens", 0)),
        )
        return self._extract_json_dict(content), meta

    @staticmethod
    def _extract_json_dict(text: str) -> dict[str, Any]:
        import re
        cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
        if "```" in cleaned:
            m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE)
            if m:
                cleaned = m.group(1).strip()

        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise LlmClientError(f"模型未返回合法 JSON 对象: {text[:300]}")
        try:
            obj = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise LlmClientError(f"解析模型 JSON 失败 ({exc}): {cleaned[start:start + 300]}") from exc
        if not isinstance(obj, dict):
            raise LlmClientError("模型返回的顶层 JSON 不是对象字典")
        return obj
