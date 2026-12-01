"""Allowlisted generation inputs and delivery attribution, without generation calls."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from pipeline.eval.assets.support.evidence import sha256


def text_hash(value: str) -> str:
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def read_metadata(path: Path) -> tuple[dict, str | None]:
    if not path.is_file():
        return {}, 'metadata_missing'
    try:
        value = json.loads(path.read_text())
        if not isinstance(value, dict):
            raise ValueError('metadata is not an object')
        return value, None
    except (OSError, ValueError):
        return {}, 'metadata_unreadable'


def delivery_record(artifact: Path, metadata: dict, metadata_error: str | None = None) -> dict:
    present = artifact.is_file()
    status = str(metadata.get('status', '')).lower()
    if present:
        cause = 'file_present'
    elif status in {'failed','failure','generation_failed','rejected','cancelled'} and metadata.get('native_delivered') is not True:
        cause = 'confirmed_generation_failure'
    elif status in {'success','succeeded','completed','delivered'} or metadata.get('native_delivered') is True:
        cause = 'reported_generated_local_missing'
    elif status in {'pending','running','processing','queued'}:
        cause = 'generation_pending'
    else:
        cause = 'local_missing_cause_unknown'
    return dict(status='present' if present else 'missing', cause=cause,
        generation_failure_confirmed=cause=='confirmed_generation_failure',
        metadata_error=metadata_error,
        # Do not claim download/path diagnosis just from a vendor success flag.
        local_missing_diagnosis='download_or_path_unresolved' if cause=='reported_generated_local_missing' else None,
        integrity='not_checked')


def input_record(artifact: Path, metadata_path: Path, *, game_id: str, task_id: str) -> dict:
    metadata, error = read_metadata(metadata_path)
    record = dict(schema_version='asset_input_provenance.v1', metadata_path=str(metadata_path),
        metadata_sha256=sha256(metadata_path) if metadata_path.is_file() else None,
        artifact_sha256=sha256(artifact) if artifact.is_file() else None,
        inputs={}, verified_fields=[], verified_reference_sha256=[], gaps=[], proof_level='missing')
    if error:
        record['gaps'].append(error)
        return record
    linked_task = metadata.get('task_id_input', metadata.get('task_id'))
    if linked_task is not None and linked_task != task_id:
        record['gaps'].append('metadata_task_id_mismatch')
        return record
    if metadata.get('game_id') not in {None, game_id}:
        record['gaps'].append('metadata_game_id_mismatch')
        return record
    digest = metadata.get('artifact_sha256') or metadata.get('sha256')
    if digest and record['artifact_sha256'] and digest != record['artifact_sha256']:
        record['gaps'].append('metadata_artifact_hash_mismatch')
        return record
    record['artifact_binding'] = 'hash_verified' if digest and record['artifact_sha256'] else 'task_directory_only'
    request = metadata.get('request') or (metadata.get('generation') or {}).get('request')
    supplied = request.get('input', request) if isinstance(request, dict) else {}
    prompt = supplied.get('prompt')
    if isinstance(prompt, str) and prompt:
        expected = metadata.get('prompt_sha256')
        if expected and text_hash(prompt) != expected:
            record['gaps'].append('submitted_prompt_hash_mismatch')
        else:
            record['inputs']['submitted_prompt'] = dict(value=prompt, sha256=text_hash(prompt),
                source='meta.request.input.prompt' if metadata.get('request') else 'meta.generation.request.prompt')
            record['verified_fields'].append('submitted_prompt')
            record['proof_level'] = 'recorded_request_payload'
    for key in ('text','language','speaker_id','emotion'):
        value = supplied.get(key)
        if isinstance(value,str) and value:
            field = 'submitted_'+key
            record['inputs'][field] = dict(value=value,sha256=text_hash(value),source='recorded_request.'+key)
            record['verified_fields'].append(field)
    record['submitted_references'] = []
    for key in ('image','image_url','image_urls','reference_image','reference_images'):
        value = supplied.get(key)
        if value is not None:
            # Only input locations/content hashes, never arbitrary request headers/tokens.
            encoded = json.dumps(value,ensure_ascii=False,sort_keys=True)
            record['submitted_references'].append(dict(request_field=key,
                submitted_value_sha256=text_hash(encoded), content_binding='unverified_image_bytes'))
    # Shared prompts and TTS fields are valuable trace records, but are not a recovered request.
    for key in ('shared_prompt','prompt','text','language','speaker_id','emotion'):
        value = metadata.get(key)
        if isinstance(value, str) and value:
            record['inputs'][key] = dict(value=value, sha256=text_hash(value), source='meta.'+key)
    if record['verified_fields']:
        record['proof_level'] = 'recorded_request_payload'
    else:
        record['gaps'].append('submitted_request_payload_unavailable')
        if record['inputs']:
            record['proof_level'] = 'logged_input_fields_only'
    # Never promote full_context, current canonical specs or later references to submitted inputs.
    record['gaps'].append('complete_reference_submission_not_proven')
    return record


def generation_context_record(metadata: dict) -> dict:
    """Historical context is verified only in an actual submitted request payload."""
    generation = metadata.get('generation')
    request = metadata.get('request') or (generation.get('request') if isinstance(generation,dict) else None)
    if isinstance(request, dict):
        supplied = request.get('input', request)
        if isinstance(supplied,dict):
            prompt = supplied.get('prompt')
            prompt = prompt if isinstance(prompt,str) else ''
            has_context = bool(supplied.get('game_context') or supplied.get('game_synopsis') or
                               any(tag in prompt for tag in ('[GAME CONTEXT]', 'Game context (excerpt):', '[GAME SYNOPSIS]')))
            return dict(context_in_generation='VERIFIED' if has_context else 'NOT_PROVIDED',
                        basis='recorded request.input',payload_sha256=text_hash(json.dumps(request,ensure_ascii=False,sort_keys=True)))
    shared = metadata.get('shared_prompt')
    return dict(context_in_generation='UNKNOWN',basis='no recovered valid provider request payload',
                recorded_context_condition=metadata.get('context_condition'),
                shared_prompt_has_context=isinstance(shared,str) and 'Game context' in shared,
                note='Recorded shared prompt/context is not proof of what provider received.')
