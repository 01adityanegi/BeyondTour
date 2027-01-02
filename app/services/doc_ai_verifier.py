"""AI-powered verification document checker using local integrity checks and Gemini Vision."""
import base64
import io
import json
import logging
import re
from datetime import datetime, timezone

import requests
from flask import current_app
from PIL import Image, ImageStat, UnidentifiedImageError

from app.resilience import get_breaker

logger = logging.getLogger(__name__)

EXPECTED_DOC_DESCRIPTIONS = {
    'guide': 'Government ID (Aadhaar, PAN, Passport, Voter ID, Driving License) or Uttarakhand Tourism/Trekking Guide License',
    'guide_license': 'Government ID (Aadhaar, PAN, Passport, Voter ID, Driving License) or Tourism Guide License',
    'taxi': 'Commercial Taxi Permit, Vehicle Registration Certificate (RC), or Driving License',
    'taxi_permit_rc': 'Commercial Taxi Permit, Vehicle Registration Certificate (RC), or Driving License',
    'hotel': 'Homestay/Hotel Registration Certificate, Trade License, or Government ID',
    'homestay_reg': 'Homestay/Hotel Registration Certificate, Trade License, or Government ID',
    'local_business': 'Business/Shop Registration (GST, Udyam, Trade License) or Government ID',
    'business_reg': 'Business/Shop Registration (GST, Udyam, Trade License) or Government ID',
}

MIN_IMAGE_DIMENSION = 200
MIN_IMAGE_STDDEV = 5.0
GEMINI_DOC_TIMEOUT = (2.0, 10.0)


def _utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _inspect_file_locally(file_bytes: bytes, mime_type: str) -> tuple[bool, list[str], dict]:
    """Run deterministic local quality & integrity checks on image or PDF bytes."""
    issues: list[str] = []
    meta: dict = {}

    if not file_bytes:
        return False, ['Document file is empty.'], meta

    if mime_type in ('image/jpeg', 'image/png'):
        try:
            with Image.open(io.BytesIO(file_bytes)) as img:
                img.verify()
            with Image.open(io.BytesIO(file_bytes)) as img:
                width, height = img.size
                meta['width'] = width
                meta['height'] = height
                if width < MIN_IMAGE_DIMENSION or height < MIN_IMAGE_DIMENSION:
                    issues.append(
                        f'Image resolution is too low ({width}x{height}px). Please upload a clear photo at least {MIN_IMAGE_DIMENSION}x{MIN_IMAGE_DIMENSION}px.'
                    )
                gray = img.convert('L')
                stddev = ImageStat.Stat(gray).stddev[0]
                meta['contrast_stddev'] = round(stddev, 2)
                if stddev < MIN_IMAGE_STDDEV:
                    issues.append('Image appears blank or has almost no visual detail.')
        except (UnidentifiedImageError, OSError, ValueError):
            issues.append('Image file is corrupted or unreadable.')
            return False, issues, meta

        return len(issues) == 0, issues, meta

    if mime_type == 'application/pdf':
        if not file_bytes.startswith(b'%PDF-') or len(file_bytes) < 32:
            issues.append('PDF file is invalid or corrupted.')
            return False, issues, meta
        return True, [], meta

    issues.append(f'Unsupported document MIME type: {mime_type}.')
    return False, issues, meta


def _parse_gemini_json(text: str) -> dict | None:
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if not match:
            return None
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            return None


def _normalize_ai_result(raw: dict) -> dict:
    status = str(raw.get('ai_status', 'needs_review')).strip().lower()
    if status not in ('valid', 'needs_review', 'invalid'):
        status = 'needs_review'

    try:
        confidence = max(0, min(100, int(raw.get('confidence', 50))))
    except (TypeError, ValueError):
        confidence = 50

    issues = raw.get('issues') or []
    if not isinstance(issues, list):
        issues = [str(issues)]
    issues = [str(item).strip() for item in issues if str(item).strip()][:8]

    detected_type = str(raw.get('detected_doc_type') or 'Unknown Document').strip()[:120]
    summary = str(raw.get('summary') or '').strip()[:600]
    extracted_name = raw.get('extracted_name')
    if extracted_name is not None:
        extracted_name = str(extracted_name).strip()[:120] or None

    return {
        'ai_status': status,
        'confidence': confidence,
        'detected_doc_type': detected_type,
        'is_valid_document': bool(raw.get('is_valid_document', status == 'valid')),
        'is_legible': bool(raw.get('is_legible', status != 'invalid')),
        'matches_category': bool(raw.get('matches_category', status == 'valid')),
        'extracted_name': extracted_name,
        'issues': issues,
        'summary': summary or f'AI classified document as {detected_type} ({status}).',
    }


def _call_gemini_doc_check(
    file_bytes: bytes,
    mime_type: str,
    provider_type: str,
    doc_type: str,
    applicant_name: str = '',
    api_key: str = '',
) -> dict | None:
    """Call Gemini multimodal REST API to carefully inspect the uploaded document."""
    breaker = get_breaker('gemini')
    if not breaker.allow_request():
        logger.warning('Gemini circuit breaker is open; skipping AI document check.')
        return None

    expected_desc = (
        EXPECTED_DOC_DESCRIPTIONS.get(doc_type)
        or EXPECTED_DOC_DESCRIPTIONS.get(provider_type)
        or 'Official Government ID or Business/Service Registration Document'
    )
    applicant_line = f'Applicant Name: "{applicant_name}"\n' if applicant_name else ''

    prompt = (
        "You are a strict document verification officer for BeyondTour, an Uttarakhand travel platform.\n"
        f"Provider Role: {provider_type}\n"
        f"Expected Document: {expected_desc}\n"
        f"{applicant_line}\n"
        "Carefully inspect the attached document image or PDF and evaluate ALL of the following:\n"
        "1. Authenticity & Relevance: Is this an actual official ID, license, permit, or registration document "
        "(and NOT a random photo, selfie, landscape, meme, blank page, or unrelated screenshot)?\n"
        "2. Legibility & Completeness: Is the text readable, uncropped, and not overly blurry or obscured?\n"
        "3. Category Match: Does it match the expected document type for this provider role (or a valid Govt ID)?\n"
        "4. Consistency & Validity: Check for obvious tampering, sample/placeholder watermarks, expired dates, "
        "or clear name mismatch with the applicant name (if a name is readable).\n\n"
        "Return ONLY valid JSON with this exact schema:\n"
        "{\n"
        '  "ai_status": "valid" | "needs_review" | "invalid",\n'
        '  "confidence": 0-100,\n'
        '  "detected_doc_type": "short name of document detected, e.g. Aadhaar Card, Driving License, Vehicle RC, Unrelated Photo",\n'
        '  "is_valid_document": true/false,\n'
        '  "is_legible": true/false,\n'
        '  "matches_category": true/false,\n'
        '  "extracted_name": "name printed on document or null",\n'
        '  "issues": ["specific issue 1", "specific issue 2"],\n'
        '  "summary": "1-2 sentence objective assessment for the admin reviewer"\n'
        "}\n\n"
        "Guidelines:\n"
        '- Use "invalid" when the file is clearly NOT a valid document (e.g. random photo, meme, blank, sample/fake, completely illegible).\n'
        '- Use "needs_review" when it looks like a real document but has partial blur, glare, cropped edges, expired date, or minor mismatch.\n'
        '- Use "valid" when it is a clear, legible, relevant official document.'
    )

    encoded_b64 = base64.b64encode(file_bytes).decode('ascii')
    url = f'https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={api_key}'
    payload = {
        'contents': [
            {
                'parts': [
                    {'text': prompt},
                    {
                        'inline_data': {
                            'mime_type': mime_type,
                            'data': encoded_b64,
                        }
                    },
                ]
            }
        ],
        'generationConfig': {
            'temperature': 0.1,
            'responseMimeType': 'application/json',
        },
    }

    try:
        resp = requests.post(url, json=payload, timeout=GEMINI_DOC_TIMEOUT)
        if resp.status_code == 200:
            data = resp.json()
            text_resp = (
                data.get('candidates', [{}])[0]
                .get('content', {})
                .get('parts', [{}])[0]
                .get('text', '')
            )
            parsed = _parse_gemini_json(text_resp)
            if parsed:
                breaker.record_success()
                return _normalize_ai_result(parsed)
        logger.warning('Gemini doc check returned unexpected status=%s', resp.status_code)
        breaker.record_failure()
    except Exception as exc:
        logger.warning('Gemini doc check failed: %s', exc)
        try:
            breaker.record_failure()
        except Exception:
            pass

    return None


def verify_document_with_ai(
    file_bytes: bytes,
    mime_type: str,
    provider_type: str,
    doc_type: str,
    applicant_name: str = '',
) -> dict:
    """Validate a verification document using local quality checks + Gemini Vision AI."""
    ok_local, local_issues, local_meta = _inspect_file_locally(file_bytes, mime_type)
    if not ok_local:
        return {
            'ai_status': 'invalid',
            'confidence': 95,
            'detected_doc_type': 'Invalid / Low-Quality File',
            'is_valid_document': False,
            'is_legible': False,
            'matches_category': False,
            'extracted_name': None,
            'issues': local_issues,
            'summary': local_issues[0] if local_issues else 'Document failed local quality inspection.',
            'local_meta': local_meta,
        }

    api_key = current_app.config.get('GEMINI_API_KEY')
    stub_ai = current_app.config.get('STUB_AI', True)
    if api_key and not stub_ai:
        ai_res = _call_gemini_doc_check(
            file_bytes=file_bytes,
            mime_type=mime_type,
            provider_type=provider_type,
            doc_type=doc_type,
            applicant_name=applicant_name,
            api_key=api_key,
        )
        if ai_res:
            ai_res['local_meta'] = local_meta
            return ai_res

    return {
        'ai_status': 'unavailable',
        'confidence': 0,
        'detected_doc_type': 'Pending Manual Review',
        'is_valid_document': True,
        'is_legible': True,
        'matches_category': True,
        'extracted_name': None,
        'issues': [],
        'summary': 'File integrity passed locally. Automated AI check unavailable; manual admin review required.',
        'local_meta': local_meta,
    }


def apply_ai_check_to_doc(doc, result: dict) -> None:
    """Persist AI verification result fields onto a VerificationDocument model instance."""
    doc.ai_status = result.get('ai_status', 'unavailable')
    doc.ai_confidence = result.get('confidence', 0)
    doc.ai_detected_type = result.get('detected_doc_type')
    doc.ai_summary = result.get('summary')
    doc.ai_issues = json.dumps(result.get('issues') or [])
    doc.ai_checked_at = _utc_now_naive()
