from fastapi.testclient import TestClient
from app.main import app
client = TestClient(app)
import time

def test_registration_login_and_dashboard():
    registration = client.post('/auth/register', json={
        'email': 'builder@example.com', 'display_name': 'EPIC Builder', 'password': 'strongpass123'
    })
    assert registration.status_code == 201
    token = registration.json()['access_token']
    headers = {'Authorization': f'Bearer {token}'}
    me = client.get('/auth/me', headers=headers)
    assert me.status_code == 200
    assert me.json()['display_name'] == 'EPIC Builder'
    dashboard = client.get('/dashboard/summary', headers=headers)
    assert dashboard.status_code == 200
    assert dashboard.json()['counts']['debates'] >= 0
    login = client.post('/auth/login', json={'email':'builder@example.com','password':'strongpass123'})
    assert login.status_code == 200
    logout = client.post('/auth/logout', headers={'Authorization': f'Bearer {login.json()["access_token"]}'})
    assert logout.status_code == 204
    assert client.get('/auth/me', headers={'Authorization': f'Bearer {login.json()["access_token"]}'}).status_code == 401


def test_automatic_research_worker_advances_job():
    created = client.post('/knowledge/jobs/auto', json={'query':'Test background research','dossier_id':None})
    assert created.status_code == 201
    job_id = created.json()['id']
    current = client.get(f'/knowledge/jobs/{job_id}').json()
    assert current['status'] == 'queued'
    from app.services.factcheck.http import HttpResponse, set_transport
    from app.services.research_worker import process_job

    class EmptyTransport:
        def request(self, method, url, headers=None, data=None):
            if 'esearch.fcgi' in url:
                return HttpResponse(status=200, url=url, body=b'{"esearchresult":{"idlist":[]}}', content_type='application/json')
            if 'crossref.org' in url:
                return HttpResponse(status=200, url=url, body=b'{"message":{"items":[]}}', content_type='application/json')
            if 'openalex.org' in url or 'europepmc' in url or 'federalregister.gov' in url or 'courtlistener.com' in url or 'data.gov' in url or 'worldbank.org' in url or 'loc.gov' in url or 'archive.org' in url:
                body = b'{"results":[],"resultList":{"result":[]},"response":{"docs":[]},"documents":{},"result":{"results":[]}}'
                return HttpResponse(status=200, url=url, body=body, content_type='application/json')
            return HttpResponse(status=200, url=url, body=b'{}', content_type='application/json')

    set_transport(EmptyTransport())
    try:
        process_job(job_id)
    finally:
        set_transport(None)
    current = client.get(f'/knowledge/jobs/{job_id}').json()
    assert current['status'] == 'completed'
    assert current['progress_percent'] == 100
    assert current['result_summary']
    assert 'no records' in current['result_summary'].lower() or 'no relevant records' in current['result_summary'].lower()
    events = client.get(f'/knowledge/jobs/{job_id}/events').json()
    assert events[-1]['step'] in {'Search finished', 'Search partly finished'}
