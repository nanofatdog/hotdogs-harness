"""OpenAI-compatible LLM adapter (SSE streaming) — stdlib only.

The adapter seam: any OpenAI-compatible server works (llama.cpp, vLLM,
Ollama, OpenRouter, ...). Configure via config.toml [provider]
or HH_BASE_URL / HH_API_KEY / HH_MODEL env overrides.
"""
import http.client
import json
import time
import urllib.error
import urllib.request


class LLMError(Exception):
    pass


class LLM:
    def __init__(self, base_url, api_key="", model="", temperature=0.6,
                 timeout=600, retries=2):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key or ""
        self.model = model
        self.temperature = temperature
        self.timeout = timeout
        self.retries = retries

    # -- public -----------------------------------------------------------
    def stream_chat(self, messages, tools=None, reasoning_effort=None, max_tokens=None,
                     model=None, base_url=None, api_key=None):
        """Per-call model/base_url/api_key overrides: sub-agent model
        selection (dsh subagent-model-selection port) without mutating
        the shared adapter — safe across parallel child threads."""
        """Yield ('chunk'|'reasoning', text) frames, ending with ('final', message).

        reasoning_effort wire mapping (verified against llama.cpp .37:8080):
        'auto'/None -> parameter omitted (server default);
        'off'/'none' -> reasoning_effort="none" (explicitly disables thinking —
        omission does NOT disable think-by-default models);
        minimal|low|medium|high|xhigh|max -> sent as-is.
        Servers that reject the parameter (HTTP 400) get a graceful retry
        without it, then a streaming->plain fallback (dsh-style resilience).
        """
        bu = (base_url or self.base_url).rstrip("/")
        ak = api_key if api_key is not None else self.api_key
        payload = {
            "model": model or self.model,
            "messages": messages,
            "temperature": self.temperature,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if max_tokens:
            try:
                payload["max_tokens"] = int(max_tokens)
            except (TypeError, ValueError):
                pass
        eff = str(reasoning_effort or "auto").lower()
        if eff not in ("auto", ""):
            payload["reasoning_effort"] = "none" if eff in ("off", "none") else reasoning_effort
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        try:
            resp = self._post(payload, bu, ak)
        except LLMError as e:
            if "HTTP 400" not in str(e):
                raise
            if "stream_options" in payload:
                # server dislikes stream_options — drop usage tracking, retry streaming
                del payload["stream_options"]
                try:
                    resp = self._post(payload, bu, ak)
                    yield from self._parse_stream(resp)
                    return
                except LLMError as e2:
                    if "HTTP 400" not in str(e2):
                        raise
            if "reasoning_effort" in payload:
                # server dislikes the effort parameter — drop it, keep streaming
                del payload["reasoning_effort"]
                try:
                    resp = self._post(payload, bu, ak)
                except LLMError as e2:
                    if "HTTP 400" in str(e2):
                        payload["stream"] = False
                        resp = self._post(payload, bu, ak)
                        yield from self._from_complete(resp)
                        return
                    raise
            else:
                # server dislikes streaming (or stream+tools): retry once plain
                payload["stream"] = False
                resp = self._post(payload, bu, ak)
                yield from self._from_complete(resp)
                return
        yield from self._parse_stream(resp)

    def models(self):
        req = self._request(self.base_url + "/models")
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.load(r).get("data", [])

    # -- internals ------------------------------------------------------------
    def _request(self, url, data=None, api_key=None):
        headers = {"Content-Type": "application/json"} if data is not None else {}
        k = api_key if api_key is not None else self.api_key
        if k:
            headers["Authorization"] = f"Bearer {k}"
        return urllib.request.Request(url, data=data, headers=headers)

    def _post(self, payload, base_url=None, api_key=None):
        url = (base_url or self.base_url).rstrip("/") + "/chat/completions"
        body = json.dumps(payload).encode("utf-8")
        last = None
        for attempt in range(self.retries + 1):
            try:
                return urllib.request.urlopen(self._request(url, body, api_key),
                                              timeout=self.timeout)
            except urllib.error.HTTPError as e:
                snippet = ""
                try:
                    snippet = e.read(400).decode("utf-8", "replace")
                except Exception:
                    pass
                raise LLMError(f"HTTP {e.code}: {snippet}") from e
            except (urllib.error.URLError, TimeoutError, ConnectionError,
                    OSError, http.client.HTTPException) as e:
                last = e
                time.sleep(1.0 * (attempt + 1))
        raise LLMError(f"cannot reach {self.base_url}: {last}")

    def _parse_stream(self, resp):
        content_parts = []
        reasoning_parts = []
        tool_calls = {}
        usage = None
        try:
            with resp:
                for raw in resp:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    u = chunk.get("usage")
                    if u:
                        usage = u   # usage chunk carries empty choices — capture before the skip
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    rc = delta.get("reasoning_content") or delta.get("reasoning")
                    if rc:
                        reasoning_parts.append(rc)
                        yield ("reasoning", rc)
                    text = delta.get("content")
                    if text:
                        content_parts.append(text)
                        yield ("chunk", text)
                    for tc in delta.get("tool_calls") or []:
                        idx = tc.get("index", 0)
                        acc = tool_calls.setdefault(
                            idx, {"id": "", "name": "", "arguments": ""})
                        if tc.get("id"):
                            acc["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name") and not acc["name"]:
                            acc["name"] = fn["name"]
                        if fn.get("arguments"):
                            acc["arguments"] += fn["arguments"]
        except (urllib.error.URLError, TimeoutError, ConnectionError,
                OSError, http.client.HTTPException) as e:
            raise LLMError(f"stream interrupted: {e}") from e
        final = {
            "role": "assistant",
            "content": "".join(content_parts) or None,
            "tool_calls": [_finalize_tc(acc) for _, acc in sorted(tool_calls.items())],
        }
        if reasoning_parts:
            final["reasoning_content"] = "".join(reasoning_parts)
        if usage:
            final["usage"] = usage
        yield ("final", final)

    def _from_complete(self, resp):
        with resp:
            data = json.load(resp)
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        rc = msg.get("reasoning_content") or msg.get("reasoning")
        if rc:
            yield ("reasoning", rc)
        if msg.get("content"):
            yield ("chunk", msg["content"])
        tcs = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            tcs.append({
                "id": tc.get("id", ""),
                "name": fn.get("name", ""),
                "arguments": fn.get("arguments", ""),
            })
        final = {"role": "assistant",
                 "content": msg.get("content") or None,
                 "tool_calls": tcs}
        if rc:
            final["reasoning_content"] = rc
        if data.get("usage"):
            final["usage"] = data["usage"]
        yield ("final", final)


def _finalize_tc(acc):
    args = acc.get("arguments") or "{}"
    try:
        parsed = json.loads(args) if args.strip() else {}
    except json.JSONDecodeError:
        parsed = {}
    return {"id": acc.get("id") or "", "name": acc.get("name", ""),
            "args": parsed, "arguments": args}