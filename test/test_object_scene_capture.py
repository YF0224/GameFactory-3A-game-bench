"""Object tiers require recorder-instance provenance; unrelated modalities stay unchanged."""
import copy
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from pipeline.eval.refinement import metrics, object_capture
from pipeline.eval.whitebox.evidence import evidence
from pipeline.eval.whitebox.judge import judge

ASSET = 'G001_obj_001'
SCENE = object_capture.scene_view_id(ASSET)


def verdict(metric='import', frame=SCENE):
    basic_flags, result_flags = metrics._MECH_FLAGS if metric == 'import' else metrics._GF_FLAGS
    return {
        'source_existence': {'status': 'EXISTS', 'evidence': [
            {'id': 'SRC:Assets/Bindings.cs', 'line_start': 1, 'line_end': 2}]},
        'basic_function': {'status': 'NORMAL', 'trigger_mode': 'automatic',
            'replacement_proven': True, 'triggered_observed': True,
            'processing_basis': 'visual_effect', 'counterexample': '',
            'evidence': [{'id': 'VIEW:' + ASSET, 'line_start': 0, 'line_end': 0}],
            **dict.fromkeys(basic_flags, True)},
        'result_outcome': {'status': 'ACHIEVED', 'frame_assessment': metrics.METRICS[metric].CLEAR,
            'result_frame_id': frame, 'processing_proven': True, 'counterexample': '',
            'evidence': [{'id': frame, 'line_start': 0, 'line_end': 0}],
            **dict.fromkeys(result_flags, True)},
        'diagnostics': [],
    }


def row(metric='import', kind='3d_object'):
    return {'id': 'check.' + metric, 'mode': 'visual', 'metric': metric,
            'asset_kind': kind, 'asset_id': ASSET}


def capture_item(streamed=True, **changes):
    return dict(id=SCENE, asset_id=ASSET, object_capture_policy=object_capture.POLICY,
                scene_instance_verified=True, textures_fully_streamed=streamed, **changes)


def scored(metric, v, item=None):
    object_capture.attach_proof(row(metric), v, [] if item is None else [item])
    return metrics.METRICS[metric].credit(row(metric), v)


@pytest.mark.parametrize('metric', ['import', 'texture'])
def test_scene_instance_required_for_100_preview_caps_at_50(metric):
    assert scored(metric, verdict(metric), capture_item()) == 1
    assert scored(metric, verdict(metric)) == .5
    assert scored(metric, verdict(metric, 'VIEW:' + ASSET), capture_item()) == .5
    assert scored(metric, verdict(metric, 'FRAME:T1:00001'), capture_item()) == .5
    wrong = capture_item()
    wrong['asset_id'] = 'G001_obj_other'
    assert scored(metric, verdict(metric), wrong) == .5
    invalid = capture_item()
    invalid['scene_instance_verified'] = False
    assert scored(metric, verdict(metric), invalid) == .5


def test_texture_uses_source_render_and_scene_tiers_not_logs_or_clean_runs():
    v = verdict('texture')
    v['basic_function']['status'] = 'UNOBSERVED'
    v['result_outcome']['status'] = 'NOT_PROVEN'
    assert scored('texture', copy.deepcopy(v)) == .1
    v['source_existence']['evidence'][0]['id'] = 'SRC:Assets/Surface.mat'
    assert scored('texture', copy.deepcopy(v)) == .1
    v['source_existence']['status'] = 'UNVERIFIED'
    assert scored('texture', copy.deepcopy(v)) is None
    v['source_existence']['status'] = 'ABSENT'
    assert scored('texture', copy.deepcopy(v)) == 0
    v = verdict('texture', 'LOG:T1:game')
    v['basic_function']['evidence'] = [{'id': 'LOG:T1:game', 'line_start': 1, 'line_end': 2}]
    v['_direct_clean_run'] = True
    assert scored('texture', v) == .1
    assert scored('texture', verdict('texture'), capture_item(streamed=False)) == .5
    assert scored('import', verdict(), capture_item(streamed=False)) == 1


def test_import_binding_and_texture_bug_remain_distinct():
    v = verdict()
    v['basic_function']['replacement_proven'] = False
    assert scored('import', v, capture_item()) == .1
    v = verdict('texture')
    v['basic_function'].update(status='BUG', counterexample='Visible default pink material')
    assert scored('texture', v, capture_item()) == 0
    v = verdict('texture')
    v['result_outcome']['status'] = 'HARNESS_ERROR'
    with pytest.raises(ValueError, match='HARNESS_ERROR'):
        scored('texture', v)


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def shot_fixture(folder):
    folder.mkdir(parents=True, exist_ok=True)
    files = []
    for i in range(4):
        im = Image.new('RGB', (16, 16), 'black')
        im.paste('white', (4, 4, 12, 12))
        path = folder / f'{i}.png'
        im.save(path)
        files.append({'file': path.name, 'ok': True})
    return {'id': ASSET, 'view_mode': 'game', 'spawned': False, 'placed_components': 1,
            'identity_basis': 'asset_path', 'matched_resource_paths': ['Assets/Object.glb'],
            'streaming': {'fully_streamed': True}, 'files': files}


def test_capture_attestation_rejects_preview_heuristic_blank_or_missing(tmp_path):
    shot = shot_fixture(tmp_path/'shots')
    assert object_capture.verified_capture(shot, tmp_path/'shots')
    for updates in [{'spawned': True}, {'view_mode': 'neutral'}, {'identity_basis': 'vertex_count'},
                    {'placed_components': 0}, {'matched_resource_paths': []}]:
        assert not object_capture.verified_capture(dict(shot, **updates), tmp_path/'shots')
    Image.new('RGB', (16, 16), 'black').save(tmp_path/'shots/0.png')
    assert not object_capture.verified_capture(shot, tmp_path/'shots')
    (tmp_path/'shots/0.png').unlink()
    assert not object_capture.verified_capture(shot, tmp_path/'shots')


def test_scene_capture_not_hidden_by_existing_preview_and_sent_metadata(tmp_path):
    shots = tmp_path/'takes/1/record/native/asset_shots'
    shot = shot_fixture(shots)
    write(shots/'asset_shots.json', {'assets': [shot]})
    write(tmp_path/'manifest.json', {'game_id': 'G001_game'})
    write(tmp_path/'input/criteria.json', {'criteria': [row(), row('texture')]})
    with patch('pipeline.eval.refinement.texture_ingame.latest_shots', return_value=shots):
        items = evidence._ingame_shot_items(tmp_path, {ASSET})
    item = next(i for i in items if i['id'] == SCENE)
    assert item['scene_instance_verified'] and item['textures_fully_streamed']
    assert set(item['check_ids']) == {'check.import', 'check.texture'}
    # The same VIEW from another check or a model-supplied private flag cannot grant full credit.
    v = verdict()
    v['_object_scene_evidence_ids'] = [SCENE]
    allowed = {'SRC:Assets/Bindings.cs': {1, 2}, 'VIEW:' + ASSET: 'image', SCENE: 'image'}
    checked = judge.enforce(row(), v, allowed, metrics=metrics.METRICS, capture_items=items)
    assert metrics.METRICS['import'].credit(row(), checked) == 1
    del allowed[SCENE]
    checked = judge.enforce(row(), v, allowed, metrics=metrics.METRICS, capture_items=items)
    assert metrics.METRICS['import'].credit(row(), checked) == .5


def test_other_modality_imports_do_not_require_object_capture():
    for kind in ('3d_scene', 'scene', 'motion', 'cg_video', 'audio'):
        v = verdict()
        r = row(kind=kind)
        if kind in ('scene', '3d_scene'):
            v['result_outcome']['result_frame_id'] = 'VIEW:' + ASSET
            v['result_outcome']['evidence'][0]['id'] = 'VIEW:' + ASSET
        elif kind in ('motion', 'cg_video'):
            v['result_outcome']['result_frame_id'] = 'FRAME:T1:00001'
            v['result_outcome']['evidence'] = [
                {'id': 'FRAME:T1:00001', 'line_start': 0},
                {'id': 'ASSET_EVENT:T1:' + ASSET, 'line_start': 1}]
        else:
            r.update(audio_ref_wav='ref.wav', audio_rec_wav='rec.wav', audio_events_jsonl='events.jsonl')
            v['result_outcome']['evidence'] = [{'id': 'ASSET_EVENT:T1:' + ASSET, 'line_start': 1}]
        with patch('pipeline.eval.refinement.audio_identity.check_audio_identity',
                   return_value={'fpcalc_available': True, 'matched': True}):
            assert metrics.METRICS['import'].credit(r, v) == 1
    # Scene texture retains its existing branch, not the object's new 10/50/100 implementation.
    assert metrics.METRICS['texture'].credit(row('texture', '3d_scene'), verdict('texture')) == 1


@pytest.mark.parametrize('metric', ['import', 'texture'])
def test_actual_judge_prompt_delivers_object_policy_and_capture_metadata(tmp_path, metric):
    r = dict(row(metric), group='asset', requirement='Integrate the specified object.')
    write(tmp_path/'input/criteria.json', {'criteria': [r]})
    item = dict(capture_item(), type='image', path=str(tmp_path/'scene.png'))
    allowed = {'SRC:Assets/Bindings.cs': {1, 2}, 'VIEW:' + ASSET: 'image', SCENE: 'image'}
    packet = {'items': [item], 'action_links': [], 'takes': [1]}
    manifest = {'suite': 'refinement', 'models': {'judge': 'offline-mock'},
                'budget': {'judge_timeout_s': 1}}
    calls = []

    def model_call(*args, **kwargs):
        calls.append(kwargs)
        return {'checks': {r['id']: verdict(metric)}}

    with patch.object(judge, 'packet', return_value=('SOURCE CONTEXT', allowed, [])), \
         patch.object(judge, 'size_shards', side_effect=lambda rows, *args: [rows] if rows else []), \
         patch.object(judge, 'shard_images', return_value=([item['path']], allowed, '')), \
         patch.object(judge, 'accepted_response', return_value=None), \
         patch.object(judge, 'call_model', side_effect=model_call):
        result = judge.judge(tmp_path, manifest, packet, 'evidence',
                             standards={metric: {'checks': {r['id']: {}}}})
    assert len(calls) == 1
    prompt = calls[0]['prompt']
    assert '[3d_object ONLY; current policy overrides' in prompt
    assert 'player-camera visibility is not required' in prompt
    assert 'Spawned preview copies and vertex-count-only' in prompt
    image_map = json.loads(prompt.split('IMAGE ID MAP (images sent in this call)\n')[1])
    assert image_map[0]['scene_instance_verified'] is True
    assert image_map[0]['object_capture_policy'] == object_capture.POLICY
    assert calls[0]['images'] == [item['path']]
    assert metrics.METRICS[metric].credit(r, result[r['id']]) == 1
