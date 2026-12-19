"""Private verification document storage, strict upload validation, and short-lived signed URLs."""
import os
import uuid
from flask import current_app
from werkzeug.utils import secure_filename
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

ALLOWED_DOC_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.pdf'}
ALLOWED_DOC_MIMES = {
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.png': 'image/png',
    '.pdf': 'application/pdf',
}
MAX_DOC_BYTES = 5 * 1024 * 1024  # 5 MB


def get_private_doc_dir() -> str:
    """Return private storage directory outside static/ so files are never publicly served."""
    if os.environ.get('VERCEL'):
        doc_dir = '/tmp/private_docs'
    else:
        doc_dir = os.path.join(current_app.instance_path, 'private_docs')
    os.makedirs(doc_dir, exist_ok=True)
    return doc_dir


def _validate_magic_bytes(header: bytes, ext: str) -> bool:
    """Verify file signature matches declared extension to block spoofed uploads."""
    if ext in ('.jpg', '.jpeg'):
        return header.startswith(b'\xff\xd8\xff')
    if ext == '.png':
        return header.startswith(b'\x89PNG\r\n\x1a\n')
    if ext == '.pdf':
        return header.startswith(b'%PDF-')
    return False


def save_private_document(file_storage) -> tuple[dict | None, str | None]:
    """Validate and store a verification document in private storage.

    Returns (metadata_dict, None) on success, or (None, error_message) on failure.
    """
    if not file_storage or not file_storage.filename:
        return None, 'No verification document file was provided.'

    safe_original = secure_filename(file_storage.filename)
    _, ext = os.path.splitext(safe_original)
    ext = ext.lower()
    if ext not in ALLOWED_DOC_EXTENSIONS:
        return None, 'Invalid file type. Only JPEG, PNG, and PDF documents are allowed.'

    raw = file_storage.read(MAX_DOC_BYTES + 1)
    if not raw:
        return None, 'Uploaded file is empty.'
    if len(raw) > MAX_DOC_BYTES:
        return None, 'File exceeds the 5 MB maximum size limit.'

    if not _validate_magic_bytes(raw[:16], ext):
        return None, 'File contents do not match the declared JPEG, PNG, or PDF format.'

    stored_name = f"{uuid.uuid4().hex}{ext}"
    try:
        dest_path = os.path.join(get_private_doc_dir(), stored_name)
        with open(dest_path, 'wb') as f:
            f.write(raw)
    except OSError:
        # On read-only filesystems, file_bytes in DB serves as primary storage
        pass

    return {
        'stored_filename': stored_name,
        'original_filename': safe_original,
        'mime_type': ALLOWED_DOC_MIMES[ext],
        'file_size': len(raw),
        'file_bytes': raw,
    }, None


def _get_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt='private-doc-access-v1')


def generate_signed_doc_token(doc_id: int) -> str:
    """Create a short-lived signed token for admin-only document viewing."""
    return _get_serializer().dumps({'doc_id': int(doc_id)})


def verify_signed_doc_token(token: str, max_age_seconds: int = 300) -> int | None:
    """Verify a signed document token (default 5-minute TTL) and return doc_id or None."""
    try:
        data = _get_serializer().loads(token, max_age=max_age_seconds)
        return int(data.get('doc_id'))
    except (BadSignature, SignatureExpired, TypeError, ValueError):
        return None
