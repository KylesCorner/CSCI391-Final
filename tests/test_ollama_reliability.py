"""Mock transport tests for configurable timeout and numeric telemetry."""
from pathlib import Path
import sys
import httpx
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
from llm import LLM, ollama_metrics
from tool_result import ToolFailure


def test_configurable_read_timeout(monkeypatch):
    monkeypatch.setenv('OLLAMA_READ_TIMEOUT', '240')
    monkeypatch.setenv('OLLAMA_CONNECT_TIMEOUT', '15')
    real = httpx.Client
    def fail(request):
        raise httpx.ReadTimeout('fixture private text', request=request)
    monkeypatch.setattr('llm.httpx.Client', lambda **kw: real(transport=httpx.MockTransport(fail), **kw))
    model = LLM('ollama')
    with pytest.raises(ToolFailure) as caught:
        model.chat([])
    assert caught.value.details['timeout_seconds'] == 240
    assert model.last_metrics['timeout_phase'] == 'read'
    assert model.last_metrics['timeout_seconds'] == 240
    assert 'fixture private text' not in str(caught.value)


@pytest.mark.parametrize('value', ['0', '-1', 'nan', 'inf', 'bad'])
def test_invalid_timeout_rejected(monkeypatch, value):
    monkeypatch.setenv('OLLAMA_READ_TIMEOUT', value)
    with pytest.raises(ValueError, match='OLLAMA_READ_TIMEOUT'):
        LLM('ollama')


def test_metrics_safe_and_numeric():
    data = {'prompt_eval_count': 200, 'eval_count': 50,
            'eval_duration': 2_000_000_000, 'load_duration': 10_000_000,
            'message': {'content': 'private text'}, 'total_duration': 3_000_000_000}
    metrics = ollama_metrics(data, 3.2, 8192)
    assert metrics['generation_tokens_per_s'] == 25.0
    assert metrics['load_duration_ms'] == 10.0
    assert metrics['total_duration_ms'] == 3000.0
    assert 'private text' not in str(metrics)


def test_context_and_metrics_on_success(monkeypatch):
    monkeypatch.setenv('OLLAMA_NUM_CTX', '8192')
    real = httpx.Client
    def success(request):
        import json
        assert json.loads(request.content)['options']['num_ctx'] == 8192
        return httpx.Response(200, json={'message': {'content': 'fixture'}, 'eval_count': 4, 'eval_duration': 1_000_000_000})
    monkeypatch.setattr('llm.httpx.Client', lambda **kw: real(transport=httpx.MockTransport(success), **kw))
    model = LLM('ollama')
    assert model.chat([])['message']['content'] == 'fixture'
    assert model.last_metrics['generation_tokens_per_s'] == 4.0
