"""The public artifact must reflect the final model-wide physical-piece choice."""
import copy
import importlib.util
from pathlib import Path


def test_worker_public_artifact_matches_final_model_selection(tmp_path, monkeypatch):
    from motor_ai_sim.machining import worker
    from motor_ai_sim.machining.storage import public_part
    fixture_path = Path(worker.__file__).resolve().parents[3] / 'tests/test_machining_model_tool_sets.py'
    spec = importlib.util.spec_from_file_location('publication_fixture', fixture_path)
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)

    saved = {}
    original_write = worker.atomic_json
    def record(path, payload):
        if path.name in ('part.json', 'public.part.json'):
            saved[(path.parent.name, path.name)] = copy.deepcopy(payload)
        return original_write(path, payload)
    monkeypatch.setattr(worker, 'atomic_json', record)
    fixture.test_worker_publishes_shared_routes_and_unique_summaries(tmp_path)
    final = [(ident, payload) for (ident, name), payload in saved.items() if name == 'part.json']
    assert len(final) == 2
    for ident, payload in final:
        assert saved[(ident, 'public.part.json')] == public_part(payload, False)
        assert saved[(ident, 'public.part.json')]['selected_machine_route'] == payload['selected_machine_route']
