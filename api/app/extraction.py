"""Resilient invoice extraction: Gemini, Groq fallback, then exact-file cache."""
import asyncio
import base64
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from pydantic import ValidationError

from app.config import settings
from app.schemas import ExtractedInvoice, PurchaseOrderDraft

CACHE_PATH = Path(__file__).resolve().parents[1] / "extraction_cache.json"
RETRY_DELAYS = (0.6, 1.2, 2.4)
USER_RETRY_MESSAGE = "AI extraction temporarily unavailable. Please retry."


class ExtractionError(RuntimeError):
    def __init__(self, message: str, category: str = "provider_error", details: list[dict] | None = None):
        super().__init__(message)
        self.category = category
        self.details = details or []

    def as_payload(self) -> dict:
        return {"category": self.category, "providers": self.details}


class ProviderError(ExtractionError):
    def __init__(self, provider: str, status: int | None, category: str, detail: str, retryable: bool):
        super().__init__(f"{provider} extraction failed{f' ({status})' if status else ''}: {detail}", category, [{"provider": provider, "status": status, "category": category, "retryable": retryable, "detail": detail}])
        self.provider = provider
        self.status = status
        self.retryable = retryable


def _read_cache() -> dict:
    if not CACHE_PATH.exists():
        return {}
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _write_cache(cache: dict) -> None:
    try:
        CACHE_PATH.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    except OSError:
        # A successful provider response must not be turned into a failed run
        # just because the optional local cache is unavailable.
        pass


def _validate_invoice(data: dict, provider: str) -> ExtractedInvoice:
    try:
        return ExtractedInvoice.model_validate(data)
    except ValidationError as exc:
        raise ExtractionError(f"{provider} returned invoice data that does not match the extraction schema.", "malformed_response") from exc


def _validate_purchase_order(data: dict, provider: str) -> PurchaseOrderDraft:
    try:
        return PurchaseOrderDraft.model_validate(data)
    except ValidationError as exc:
        raise ExtractionError(f"{provider} returned purchase-order data that does not match the extraction schema.", "malformed_response") from exc


def _prompt(filename: str) -> str:
    schema = json.dumps(ExtractedInvoice.model_json_schema(), indent=2)
    return f"""Extract the invoice in the attached PDF. Return JSON only, with no markdown.
Use null for a field that is not present or could not be extracted. Do not invent values.
Extract CGST, SGST, IGST, total_tax and tax_breakup_present separately.
Set tax_breakup_present to true only when the PDF explicitly contains a tax breakup.
If a tax type is explicitly shown as zero or not applicable, return 0; if it cannot be determined, return null.
Extract the complete bank account number when printed; otherwise extract only bank_account_last4. Never invent either value.
Required JSON schema:
{schema}
Source filename: {filename}
"""


def _po_prompt(filename: str) -> str:
    schema = json.dumps(PurchaseOrderDraft.model_json_schema(), indent=2)
    return f"""Extract the purchase order in the attached PDF. Return JSON only, with no markdown.
Use null for fields that are not present or cannot be read. Do not invent supplier, PO, quantity, price, tax or total values.
Extract every ordered line item separately, including line number, description, HSN when present, quantity, unit, unit price and line amount.
Required JSON schema:
{schema}
Source filename: {filename}
"""


def _parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ExtractionError("Provider returned malformed JSON.", "malformed_response") from exc


def _gemini_json(payload: dict) -> dict:
    try:
        text = "".join(part.get("text", "") for part in payload["candidates"][0]["content"]["parts"])
    except (KeyError, IndexError, TypeError) as exc:
        raise ExtractionError("Gemini returned no extraction content.", "malformed_response") from exc
    return _parse_json(text)


def _groq_json(payload: dict) -> dict:
    try:
        return _parse_json(payload["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError) as exc:
        raise ExtractionError("Groq returned no extraction content.", "malformed_response") from exc


def _http_json(request: urllib.request.Request, provider: str) -> dict:
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        if exc.code == 429:
            category, retryable = "rate_limit", True
        elif exc.code in (401, 403):
            category, retryable = "auth", False
        elif exc.code == 400:
            category, retryable = "malformed_request", False
        elif exc.code in (500, 502, 503, 504):
            category, retryable = "outage", True
        else:
            category, retryable = "provider_error", exc.code >= 500
        raise ProviderError(provider, exc.code, category, detail, retryable) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ProviderError(provider, 503, "outage", str(getattr(exc, "reason", exc)), True) from exc
    except json.JSONDecodeError as exc:
        raise ProviderError(provider, None, "malformed_response", "Provider returned invalid JSON.", False) from exc


def _retry(provider: str, operation):
    errors = []
    for attempt, delay in enumerate(RETRY_DELAYS, 1):
        try:
            return operation()
        except ProviderError as error:
            errors.extend(error.details)
            if not error.retryable or attempt == len(RETRY_DELAYS):
                raise ExtractionError(str(error), error.category, errors) from error
            time.sleep(delay)
        except ExtractionError:
            raise
    raise ExtractionError(f"{provider} extraction failed.", "provider_error", errors)


def _call_gemini_once(content: bytes, filename: str) -> ExtractedInvoice:
    model = urllib.parse.quote(settings.gemini_model, safe="")
    key = urllib.parse.quote(settings.gemini_api_key or "", safe="")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    body = {"contents": [{"parts": [{"text": _prompt(filename)}, {"inline_data": {"mime_type": "application/pdf", "data": base64.b64encode(content).decode("ascii")}}]}], "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
    return _validate_invoice(_gemini_json(_http_json(request, "gemini")), "Gemini")


def _call_gemini_po_once(content: bytes, filename: str) -> PurchaseOrderDraft:
    model = urllib.parse.quote(settings.gemini_model, safe="")
    key = urllib.parse.quote(settings.gemini_api_key or "", safe="")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    body = {"contents": [{"parts": [{"text": _po_prompt(filename)}, {"inline_data": {"mime_type": "application/pdf", "data": base64.b64encode(content).decode("ascii")}}]}], "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
    return _validate_purchase_order(_gemini_json(_http_json(request, "gemini")), "Gemini")


def _pdf_text(content: bytes) -> str:
    try:
        import fitz
        document = fitz.open(stream=content, filetype="pdf")
        return "\n\n".join(page.get_text() for page in document).strip()
    except Exception as exc:
        raise ProviderError("groq", 400, "malformed_request", f"Could not read PDF text for Groq fallback: {exc}", False) from exc


def pdf_has_text_layer(content: bytes) -> bool:
    """Detect selectable PDF text; this does not perform OCR."""
    try:
        import fitz
        document = fitz.open(stream=content, filetype="pdf")
        return any(page.get_text().strip() for page in document)
    except Exception:
        return False


def _call_groq_once(content: bytes, filename: str) -> ExtractedInvoice:
    text = _pdf_text(content)
    if not text:
        raise ProviderError("groq", 400, "malformed_request", "PDF has no readable text for the Groq fallback.", False)
    url = "https://api.groq.com/openai/v1/chat/completions"
    body = {"model": settings.groq_model, "temperature": 0, "response_format": {"type": "json_object"}, "messages": [{"role": "system", "content": "Extract invoices accurately. Return JSON only. Never invent missing values."}, {"role": "user", "content": f"{_prompt(filename)}\nPDF text:\n{text}"}]}
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json", "Authorization": f"Bearer {settings.groq_api_key}"}, method="POST")
    return _validate_invoice(_groq_json(_http_json(request, "groq")), "Groq")


def _call_groq_po_once(content: bytes, filename: str) -> PurchaseOrderDraft:
    text = _pdf_text(content)
    if not text:
        raise ProviderError("groq", 400, "malformed_request", "PDF has no readable text for the Groq fallback.", False)
    url = "https://api.groq.com/openai/v1/chat/completions"
    body = {"model": settings.groq_model, "temperature": 0, "response_format": {"type": "json_object"}, "messages": [{"role": "system", "content": "Extract purchase orders accurately. Return JSON only. Never invent missing values."}, {"role": "user", "content": f"{_po_prompt(filename)}\nPDF text:\n{text}"}]}
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json", "Authorization": f"Bearer {settings.groq_api_key}"}, method="POST")
    return _validate_purchase_order(_groq_json(_http_json(request, "groq")), "Groq")


async def extract_pdf(content: bytes, filename: str) -> tuple[ExtractedInvoice, str, str]:
    """Return invoice, source (gemini/groq/cache), and content hash."""
    fingerprint = hashlib.sha256(content).hexdigest()
    provider_errors = []
    if settings.gemini_api_key:
        try:
            invoice = await asyncio.to_thread(_retry, "gemini", lambda: _call_gemini_once(content, filename))
            cache = _read_cache(); cache[fingerprint] = invoice.model_dump(mode="json"); _write_cache(cache)
            return invoice, "gemini", fingerprint
        except ExtractionError as error:
            provider_errors.extend(error.details)
    else:
        provider_errors.append({"provider": "gemini", "status": None, "category": "not_configured", "retryable": False, "detail": "GEMINI_API_KEY is not configured."})
    if settings.groq_api_key:
        try:
            invoice = await asyncio.to_thread(_retry, "groq", lambda: _call_groq_once(content, filename))
            cache = _read_cache(); cache[fingerprint] = invoice.model_dump(mode="json"); _write_cache(cache)
            return invoice, "groq", fingerprint
        except ExtractionError as error:
            provider_errors.extend(error.details)
    else:
        provider_errors.append({"provider": "groq", "status": None, "category": "not_configured", "retryable": False, "detail": "GROQ_API_KEY is not configured."})
    cached = _read_cache().get(fingerprint)
    if cached:
        try:
            return ExtractedInvoice.model_validate(cached), "cache", fingerprint
        except Exception:
            pass
    category = next((item["category"] for item in provider_errors if item.get("category") in ("auth", "rate_limit", "outage", "malformed_request")), "unavailable")
    raise ExtractionError(USER_RETRY_MESSAGE, category, provider_errors)


async def extract_purchase_order_pdf(content: bytes, filename: str) -> tuple[PurchaseOrderDraft, str, str]:
    """Extract a PO independently from invoice extraction using the same providers."""
    fingerprint = hashlib.sha256(content).hexdigest()
    provider_errors = []
    if settings.gemini_api_key:
        try:
            draft = await asyncio.to_thread(_retry, "gemini", lambda: _call_gemini_po_once(content, filename))
            cache = _read_cache(); cache[f"po:{fingerprint}"] = draft.model_dump(mode="json"); _write_cache(cache)
            return draft, "gemini", fingerprint
        except ExtractionError as error:
            provider_errors.extend(error.details)
    else:
        provider_errors.append({"provider": "gemini", "status": None, "category": "not_configured", "retryable": False, "detail": "GEMINI_API_KEY is not configured."})
    if settings.groq_api_key:
        try:
            draft = await asyncio.to_thread(_retry, "groq", lambda: _call_groq_po_once(content, filename))
            cache = _read_cache(); cache[f"po:{fingerprint}"] = draft.model_dump(mode="json"); _write_cache(cache)
            return draft, "groq", fingerprint
        except ExtractionError as error:
            provider_errors.extend(error.details)
    else:
        provider_errors.append({"provider": "groq", "status": None, "category": "not_configured", "retryable": False, "detail": "GROQ_API_KEY is not configured."})
    cached = _read_cache().get(f"po:{fingerprint}")
    if cached:
        try:
            return PurchaseOrderDraft.model_validate(cached), "cache", fingerprint
        except ValidationError:
            pass
    category = next((item["category"] for item in provider_errors if item.get("category") in ("auth", "rate_limit", "outage", "malformed_request")), "unavailable")
    raise ExtractionError(USER_RETRY_MESSAGE, category, provider_errors)
