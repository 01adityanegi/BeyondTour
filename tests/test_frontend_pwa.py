"""Frontend, compiled Tailwind CSS, accessibility, and PWA service worker tests."""


def test_compiled_tailwind_replaces_cdn_and_a11y_landmarks(client):
    resp = client.get('/')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'cdn.tailwindcss.com' not in html
    assert '/static/css/tailwind.min.css' in html
    assert 'href="#main-content"' in html
    assert 'id="main-content"' in html
    assert 'fetchpriority="high"' in html


def test_destinations_debounced_search_and_skeleton(client):
    resp = client.get('/destinations/')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'delay:300ms' in html
    assert 'id="htmx-skeleton-loader"' in html


def test_pwa_service_worker_excludes_private_routes_and_keeps_emergency(client):
    sw_resp = client.get('/sw.js')
    assert sw_resp.status_code == 200
    sw_js = sw_resp.get_data(as_text=True)
    assert 'cdn.tailwindcss.com' not in sw_js
    assert '/static/css/tailwind.min.css' in sw_js
    assert '/safety/emergency-info' in sw_js
    assert 'isPrivatePath' in sw_js
    assert "no-store" in sw_js

    em_resp = client.get('/safety/emergency-info')
    assert em_resp.status_code == 200


def test_culture_art_page_renders_visible_content(client):
    resp = client.get('/culture/art')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'Traditional Arts & Master Artisans' in html
    assert 'x-data="artHub()"' in html
    assert 'x-data="artHub()"\n     x-cloak' not in html
    assert 'src="/static/images/Arts/' in html

