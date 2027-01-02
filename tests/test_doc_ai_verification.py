"""Tests for AI-powered verification document checking."""
import io
import json
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw

from app.extensions import db
from app.models import Guide, User, VerificationDocument
from app.services.doc_ai_verifier import verify_document_with_ai


def _make_png_bytes(width: int = 400, height: int = 300, blank: bool = False) -> bytes:
    img = Image.new('RGB', (width, height), color=(245, 245, 245))
    if not blank:
        draw = ImageDraw.Draw(img)
        draw.rectangle([20, 20, width - 20, height - 20], outline=(20, 40, 80), width=4)
        draw.text((40, 50), 'GOVERNMENT OF INDIA', fill=(10, 10, 10))
        draw.rectangle([40, 90, 120, 190], fill=(90, 120, 150))
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue()


def test_local_quality_rejects_blank_and_tiny_images(app):
    with app.app_context():
        blank_res = verify_document_with_ai(
            _make_png_bytes(400, 300, blank=True),
            'image/png',
            'guide',
            'guide_license',
        )
        assert blank_res['ai_status'] == 'invalid'
        assert blank_res['confidence'] >= 90
        assert blank_res['is_valid_document'] is False

        tiny_res = verify_document_with_ai(
            _make_png_bytes(80, 80, blank=False),
            'image/png',
            'guide',
            'guide_license',
        )
        assert tiny_res['ai_status'] == 'invalid'
        assert any('resolution' in issue.lower() for issue in tiny_res['issues'])


def test_gemini_vision_valid_document_classification(app):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        'candidates': [{
            'content': {
                'parts': [{
                    'text': json.dumps({
                        'ai_status': 'valid',
                        'confidence': 94,
                        'detected_doc_type': 'Aadhaar Card',
                        'is_valid_document': True,
                        'is_legible': True,
                        'matches_category': True,
                        'extracted_name': 'Ramesh Rawat',
                        'issues': [],
                        'summary': 'Clear, legible Aadhaar Card matching applicant.',
                    })
                }]
            }
        }]
    }

    app.config['GEMINI_API_KEY'] = 'test-key'
    app.config['STUB_AI'] = False
    with app.app_context(), patch('app.services.doc_ai_verifier.requests.post', return_value=mock_resp):
        res = verify_document_with_ai(
            _make_png_bytes(500, 350, blank=False),
            'image/png',
            'guide',
            'guide_license',
            applicant_name='Ramesh Rawat',
        )
        assert res['ai_status'] == 'valid'
        assert res['confidence'] == 94
        assert res['detected_doc_type'] == 'Aadhaar Card'
        assert res['issues'] == []


def test_signup_rejects_invalid_blank_document(client, app):
    blank_bytes = _make_png_bytes(400, 300, blank=True)
    resp = client.post(
        '/auth/signup/guide',
        data={
            'name': 'Test Guide',
            'email': 'blankguide@example.com',
            'password': 'StrongPassword123!',
            'district': 'Almora',
            'verification_doc': (io.BytesIO(blank_bytes), 'blank.png'),
        },
        content_type='multipart/form-data',
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b'Document check failed' in resp.data
    with app.app_context():
        assert User.query.filter_by(email='blankguide@example.com').first() is None


def test_signup_persists_ai_verification_fields_and_admin_recheck(client, app):
    valid_bytes = _make_png_bytes(500, 350, blank=False)
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        'candidates': [{
            'content': {
                'parts': [{
                    'text': json.dumps({
                        'ai_status': 'valid',
                        'confidence': 91,
                        'detected_doc_type': 'Guide License',
                        'is_valid_document': True,
                        'is_legible': True,
                        'matches_category': True,
                        'extracted_name': 'Karan Joshi',
                        'issues': [],
                        'summary': 'Valid Uttarakhand Guide License.',
                    })
                }]
            }
        }]
    }

    app.config['GEMINI_API_KEY'] = 'test-key'
    app.config['STUB_AI'] = False
    with patch('app.services.doc_ai_verifier.requests.post', return_value=mock_resp):
        resp = client.post(
            '/auth/signup/guide',
            data={
                'name': 'Karan Joshi',
                'email': 'karan@example.com',
                'password': 'StrongPassword123!',
                'district': 'Nainital',
                'verification_doc': (io.BytesIO(valid_bytes), 'license.png'),
            },
            content_type='multipart/form-data',
            follow_redirects=False,
        )
        assert resp.status_code in (302, 200)

    with app.app_context():
        user = User.query.filter_by(email='karan@example.com').first()
        assert user is not None
        doc = VerificationDocument.query.filter_by(user_id=user.id).first()
        assert doc is not None
        assert doc.ai_status == 'valid'
        assert doc.ai_confidence == 91
        assert doc.ai_detected_type == 'Guide License'
        doc_id = doc.id

        admin = User(name='Admin User', email='admin@example.com', role='admin')
        admin.set_password('AdminPass123!')
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id

    # Non-admin (karan, currently logged in on `client`) should be forbidden
    forbidden_resp = client.post(f'/admin/verification/doc/{doc_id}/ai-check')
    assert forbidden_resp.status_code == 403
    client.get('/auth/logout')

    from flask import g
    g.pop('_login_user', None)

    admin_client = app.test_client()
    with admin_client.session_transaction() as sess:
        sess['_user_id'] = str(admin_id)
        sess['_fresh'] = True

    mock_resp.json.return_value['candidates'][0]['content']['parts'][0]['text'] = json.dumps({
        'ai_status': 'needs_review',
        'confidence': 68,
        'detected_doc_type': 'Guide License',
        'is_valid_document': True,
        'is_legible': False,
        'matches_category': True,
        'extracted_name': 'Karan Joshi',
        'issues': ['Slight glare over license number'],
        'summary': 'Document looks authentic but license number has glare.',
    })

    with patch('app.services.doc_ai_verifier.requests.post', return_value=mock_resp):
        recheck_resp = admin_client.post(
            f'/admin/verification/doc/{doc_id}/ai-check',
            headers={'Accept': 'application/json'},
        )
        assert recheck_resp.status_code == 200
        payload = recheck_resp.get_json()
        assert payload['ai_status'] == 'needs_review'
        assert payload['ai_confidence'] == 68
        assert payload['ai_issues'] == ['Slight glare over license number']
