"""Credential-safe durable requests; transport fixtures never send to a provider."""
import io
import json
import sys
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.llm import LLMConfig, OpenAICompatibleClient
from backend.errors import ModelAPIError, ModelRequestTimeout
from backend.llm_journal import ModelRequestJournal
from backend.llm_transport import classify


KEY = 'private-fixture-credential'
CONTEXT = {'run_id':'RUN-DURABLE','node_id':'REVIEW'}


def client(path):
    result = OpenAICompatibleClient(LLMConfig(api_key=KEY, enabled=True), lambda _: None)
    result.request_journal = ModelRequestJournal(path)
    return result


def response():
    return io.BytesIO(json.dumps({'choices':[{'message':{'content':'{"ok":true}'},'finish_reason':'stop'}]}).encode())


def test_completed_request_survives_restart_without_duplicate_send_or_stored_key(tmp_path):
    database = tmp_path/'requests.db'
    with patch('backend.llm.urlopen',return_value=response()) as send:
        assert client(database).complete_json(system='Review',user='{}',context=CONTEXT)=={'ok':True}
    send.assert_called_once()
    with patch('backend.llm.urlopen',side_effect=AssertionError('duplicate send')):
        assert client(database).complete_json(system='Review',user='{}',context=CONTEXT)=={'ok':True}
    assert KEY.encode() not in database.read_bytes()


def test_unknown_delivery_is_not_automatically_resent(tmp_path):
    database = tmp_path/'requests.db'
    with patch('backend.llm.urlopen',side_effect=TimeoutError('timeout')) as send:
        with pytest.raises(ModelRequestTimeout):
            client(database).complete_json(system='Review',user='{}',context=CONTEXT)
        with pytest.raises(ModelAPIError,match='已派发'):
            client(database).complete_json(system='Review',user='{}',context=CONTEXT)
    send.assert_called_once()
    assert KEY.encode() not in database.read_bytes()


@pytest.mark.parametrize('kind',['http','transport'])
def test_provider_key_redacted_from_errors_and_journal(tmp_path,kind):
    error = HTTPError('https://provider.invalid',401,'auth',None,io.BytesIO(('invalid '+KEY).encode())) if kind=='http' else URLError(OSError('failed '+KEY))
    assert KEY not in str(classify(error,api_key=KEY))
