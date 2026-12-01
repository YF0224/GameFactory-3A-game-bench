"""Stage3 refine metrics: four dimensions, all on the 10 / 50 / 100 outcome frame.

Per check, highest supported tier (not cumulative):
  10  author source proves the refine was implemented and wired in
  50  observed working in the running game on the correct object, no known basic bug
  100 a real frame clearly shows the intended refined result
r(v) in {0, 0.1, 0.5, 1}: Pass = 1, Partial = 0.1 / 0.5, Fail = 0. A check with no
valid judgment (tool failure, self-contradictory verdict) is Unknown.

Dimensions: mechanic (Debugging), gamefeel + vfx (Game-feel Improvement),
import (Asset Import), texture (Texturing).

Per dimension c (paper eq.):  S_c = 100 * mean r over known checks,
Cov_c = known / all checks. A dimension is published once every check has been
judged (Unknown allowed, reported via Cov_c). No overall score.
"""
from __future__ import annotations

from types import SimpleNamespace

from ..whitebox.core.llm import B
from ..whitebox.metrics import gameness as _gameness
from ..whitebox.metrics import mechanic as _mechanic
from ..whitebox.metrics._formats import SOURCE_SUFFIXES, tiered_credit, tiered_schema

VERSION = 'stage3-refine-dimensions.v2'   # v2: import/texture judged on in-engine VIEW renders
ORDER = ('mechanic', 'gamefeel', 'vfx', 'import', 'texture')
IMPORT_POLICY = 'asset-import-10-50-100.20261124'

_COMMON_RULES = '''Refinement checks (tiered): assess whether the refined game achieves the refinement task goal. Award the highest supported tier per item. 10%: authored source proves the change is implemented and integrated into gameplay (names, comments, and uncalled code do not count). 50%: it is triggered in a real run, basic functionality is normal, the target is correct, and no basic bug is known, but outcome frames are insufficient. 100%: actual FRAME evidence clearly shows the frozen target outcome. Exact timing, values, curves, and all boundary branches are diagnostic only, not gates. Missing coverage is not a bug; correct rejection requires proof that the operation was processed. trigger_mode must be permitted by the frozen standard.
basic_function.triggered_observed: whether actual FRAME or game EVENT/STATE/LOG evidence from this recording shows the feature was triggered and executed (for example, game logs/events record the mechanic executing or frames show the corresponding change). This can be true without a visible target outcome. It is false when only a key was pressed or the feature was never reached; cite supporting FRAME/EVENT/LOG evidence. Game logs showing execution without errors/exceptions suffice to prove triggering. Binary outcome judgment: result_outcome=ACHIEVED means the frozen target outcome is proven by actual outcome FRAME evidence or game log/state lines establishing the postcondition (for example, revival_wave_complete plants_greened=54), citing EVENT/LOG/STATE. Frames or logs showing an incorrect outcome, error, or crash require BUG/CONTRADICTED with a counterexample (score 0). Missing triggers or insufficient evidence remain UNOBSERVED/NOT_PROVEN (no credit).
An EVENT containing "GAME CRASH" means the delivered game crashed at that time (an engine crash report with a game-code stack). If it occurs during a check action or outcome and the stack relates to that feature, it can be a basic-bug counterexample for that check; otherwise it only establishes that later checks could not be observed.
The AUDIO channel records game audio source starts/stops (object, clip, volume, mute, scene AudioListener count, audible_to_player) and measured loudness of captured output. active_listeners=0 means Unity outputs no sound and the player cannot hear it.
An EVENT only means the game recorded that event; it does not establish that the player chose an option or a step was locked. Before inferring a violated precondition from event order alone, verify in source that the state was actually locked.'''

_STANDARD_COMMON = '''Freeze the source-only outcome_frame_v1 standard for every CHECK of this refine dimension of this case,
before any runtime judge, from the refine task text, the case requirement and the author sources of ALL listed
deliveries (one per refining model). No recordings, verdicts or scores are supplied. The same goal applies to
every model. 10% implemented and wired; 50% observed working on the correct object with no known basic bug;
100% a real result frame clearly shows the intended refined outcome. Exact timings, numbers, curves, coordinates
and exhaustive branches are diagnostics only at BOTH 50 and 100 — do not reintroduce them. A single clear frame can
suffice. Copy original_requirement_diagnostic_only byte-for-byte from CHECKS.requirement. Return only the schema.'''


OBJECT_POLICY = 'object-scene-capture.20261201'
OBJECT_RULES = """
[3d_object ONLY; current policy overrides conflicting historical rules above]
Import: 10 = actual implementation code; 50 = confirmed correct replacement/binding with no basic integration bug;
100 = the specified existing instance is identified and visibly rendered by the running-scene recorder.
Texture: 10 = authored code/resources prove material/texture assignment; 50 = an engine render visibly shows
correct, non-default materials/textures; 100 = the same appearance is visibly correct on the existing scene instance.
For BOTH metrics, tier 100 requires citing VIEW:SCENE:<asset> as result_frame_id, with evaluator metadata
scene_instance_verified=true. Texture additionally requires textures_fully_streamed=true. Inspect the image:
metadata alone never proves visible geometry or correct texture appearance. Asset-path/package provenance,
not vertex counts or names alone, establishes instance identity. Dedicated cameras, isolated rendering and
temporarily revealing an existing scene instance are allowed; player-camera visibility is NOT required.
A spawned neutral preview or ordinary VIEW:<asset> cannot support 100. Neither REF nor SRCVIEW comparison is
a prerequisite for 100; they are contextual diagnostics. Do not import their color/style requirements into
these object integration checks. If outcome proof is missing, retain the highest supported 10 or 50 tier.
Logs and a clean direct-trigger call alone cannot establish material rendering or either visual full-credit tier.
These rules do not change scene, audio, motion or CG-video assessment.
"""


def _object_scene_result(verdict, texture=False):
    result = verdict['result_outcome']
    key = '_object_texture_evidence_ids' if texture else '_object_scene_evidence_ids'
    ident = result.get('result_frame_id')
    return (ident in verdict.get(key, [])
            and any(e['id'] == ident for e in result.get('evidence', [])))


def _object_texture_credit(verdict, *, basic_flags, result_flags, clear):
    """Use the normal tier validation, but cap previews/logs below scene-instance full credit."""
    import copy
    checked = copy.deepcopy(verdict)
    basic, result = checked['basic_function'], checked['result_outcome']
    if not _object_scene_result(verdict, texture=True):
        if result['status'] == 'ACHIEVED':
            result['status'] = 'NOT_PROVEN'
    # A log is not a material rendering. Tier 50 needs an actually cited engine image.
    image = any(e['id'].startswith(('VIEW:', 'FRAME:')) for e in basic.get('evidence', []))
    if basic['status'] == 'NORMAL' and not image:
        basic['status'] = 'UNOBSERVED'
    credit = tiered_credit(checked, basic_flags=basic_flags, result_flags=result_flags, clear_label=clear)
    if basic['status'] == 'BUG' or result['status'] == 'CONTRADICTED':
        return 0.0
    if credit >= 0.5:
        return credit
    source = checked['source_existence']
    bound_resource = source['status'] == 'EXISTS' and any(
        e['id'].startswith('SRC:') and e['line_start'] >= 1
        and e['id'].lower().endswith(SOURCE_SUFFIXES + ('.mat', '.material', '.asset'))
        for e in source.get('evidence', []))
    if bound_resource:
        return 0.1
    return 0.0 if source['status'] == 'ABSENT' else None


def _import_credit(row, verdict, *, result_flags, clear):
    """Asset import tiers: implementation, confirmed replacement, achieved gameplay result.

    Reference validation happens in judge.enforce. Keep a proven replacement even when
    the visible/audible result fails; result bugs disqualify 100, not the binding tier.
    """
    src, basic, result = (verdict[k] for k in ('source_existence', 'basic_function', 'result_outcome'))
    source = src['status'] == 'EXISTS' and any(
        e['id'].startswith('SRC:') and e['id'].lower().endswith(SOURCE_SUFFIXES)
        and e['line_start'] >= 1 for e in src['evidence'])
    binding = (basic['status'] == 'NORMAL' and basic.get('replacement_proven') is True
               and basic['correct_target'] and basic['functional_effect_proven']
               and basic['no_basic_bug']
               and any(e['id'].startswith(('SRC:', 'FRAME:', 'VIEW:', 'MOTION:', 'ASSET_EVENT:',
                                           'LOG:', 'STATE:', 'EVENT:')) for e in basic['evidence']))
    ids = {e['id'] for e in result['evidence']}
    runtime = any(i.startswith(('FRAME:', 'VIEW:', 'MOTION:', 'ASSET_EVENT:', 'EVENT:',
                               'LOG:', 'STATE:', 'AUDIO:')) for i in ids)
    kind = row.get('asset_kind')
    visual = bool(ids & {result['result_frame_id']}) and result['result_frame_id'].startswith(
        ('FRAME:', 'VIEW:', 'MOTION:')) and result['frame_assessment'] == clear
    if kind == 'audio':
        # 50%: has trigger event in audio_events (asset was wired and fired)
        has_event = any(i.startswith(('ASSET_EVENT:', 'AUDIO:', 'EVENT:'))
                        or (i.startswith('LOG:T') and i.endswith(':asset_events')) for i in ids)
        # 100%: additionally, Chromaprint fingerprint confirms the correct audio was played
        fingerprint_matched = False
        if has_event and runtime:
            try:
                from .audio_identity import check_audio_identity
                from pathlib import Path
                ref_wav = row.get('audio_ref_wav')
                rec_wav = row.get('audio_rec_wav')
                audio_events_path = row.get('audio_events_jsonl')
                clip_name = row.get('asset_id', '')
                if ref_wav and rec_wav and audio_events_path:
                    check = check_audio_identity(
                        Path(ref_wav), Path(rec_wav), Path(audio_events_path), clip_name)
                    if not check.get('fpcalc_available'):
                        # fpcalc not installed: skip fingerprint check, treat as unverified
                        fingerprint_matched = False
                    elif check.get('error') and check.get('trigger_count', 0) == 0:
                        # no trigger events found for this clip
                        fingerprint_matched = False
                    else:
                        fingerprint_matched = bool(check.get('matched'))
            except Exception:
                fingerprint_matched = False
        # 100% requires both event trigger AND fingerprint identity confirmation
        # 50% requires event trigger only (asset is wired and fired, identity unverified)
        result_proof = runtime and has_event and fingerprint_matched
    elif kind == 'motion':
        poses = {i.split(':')[1] for i in ids if i.startswith(('FRAME:T', 'MOTION:T'))}
        events = {i.split(':')[1] for i in ids if i.startswith('ASSET_EVENT:T')
                  or (i.startswith('LOG:T') and i.endswith(':asset_events'))}
        result_proof = visual and bool(poses & events)
    elif kind == 'cg_video':
        # 100%: visual proof of first frame + last frame (or first only if skip was detected)
        # ASSET_EVENT:T* timestamps mark the video trigger; frames at trigger start and end confirm playback
        has_event = any(i.startswith('ASSET_EVENT:')
                        or (i.startswith('LOG:T') and i.endswith(':asset_events')) for i in ids)
        # Collect timestamped frames from evidence
        frame_times = {i.split(':')[1] for i in ids if i.startswith(('FRAME:T', 'VIEW:T', 'MOTION:T'))}
        event_times = {i.split(':')[1] for i in ids if i.startswith('ASSET_EVENT:T')}
        # first + last frame overlap with event window → confirmed playback
        if has_event and len(frame_times) >= 2 and event_times:
            sorted_frames = sorted(frame_times)
            first_frame, last_frame = sorted_frames[0], sorted_frames[-1]
            # Accept if first frame is near event start; last frame optional if video was skipped
            first_ok = any(abs(float(first_frame) - float(et)) <= 2000 for et in event_times
                          if first_frame.replace('.','').isdigit() and et.replace('.','').isdigit())
            # skipped videos: only require first frame
            skipped = result.get('processing_proven') is False or any(
                'skip' in str(e.get('note', '')).lower() for e in result.get('evidence', []))
            result_proof = visual and has_event and (first_ok or (skipped and bool(frame_times & event_times)))
        else:
            result_proof = visual and has_event
    elif kind == '3d_object':
        result_proof = visual and _object_scene_result(verdict)
    else:
        result_proof = visual
    if (binding and result['status'] == 'ACHIEVED' and result_proof
            and all(result[f] for f in result_flags)
            and (result['processing_proven'] or basic['trigger_mode'] != 'rejection')):
        return 1.0
    if binding:
        return 0.5
    return 0.1 if source else 0.0


def _metric(key, name, base, schema_kwargs, flags, clear, extra_rules, extra_standard):
    def credit(row, verdict):
        basic_flags, result_flags = flags
        if verdict['basic_function']['trigger_mode'] != 'rejection':
            basic_flags = tuple(f for f in basic_flags if f != 'processing_proven')
        if key == 'texture' and row.get('asset_kind') == '3d_object':
            return _object_texture_credit(verdict, basic_flags=basic_flags, result_flags=result_flags, clear=clear)
        c = tiered_credit(verdict, basic_flags=basic_flags, result_flags=result_flags, clear_label=clear)
        if key == 'import':
            return _import_credit(row, verdict, result_flags=result_flags, clear=clear)
        # 50% floor (user decision 2026-11-10): the recording proves the feature was triggered (judge flag
        # backed by a runtime FRAME / EVENT / STATE / LOG citation; game log alone suffices, 2026-11-11) and no bug was observed -> at least 50%.
        b, r = verdict['basic_function'], verdict['result_outcome']
        runtime = {e['id'].split(':')[0] for e in b.get('evidence', []) + r.get('evidence', [])} & {'FRAME', 'EVENT', 'STATE', 'LOG', 'AUDIO', 'ASSET_EVENT'}
        if row.get('metric') in ('import', 'texture') and row.get('asset_id'):
            # the imported asset photographed inside the running game (VIEW) is runtime evidence for its own row
            runtime |= {e['id'].split(':')[0] for e in b.get('evidence', []) + r.get('evidence', [])} & {'VIEW', 'MOTION'}
        # Binary verification (user decision 2026-11-11): PASS 1.0 when the frozen target outcome is proven by a
        # result frame / in-game asset view or by the game's own log / state postcondition; FAIL 0.0 when a wrong
        # result, error or crash was observed; otherwise None = UNVERIFIED (excluded from S, counted in coverage).
        # (c above still validates the verdict: BUG / CONTRADICTED need an observed counterexample.)
        if b['status'] == 'BUG' or r['status'] == 'CONTRADICTED':
            return 0.0
        rcites = {e['id'].split(':')[0] for e in r.get('evidence', [])}
        if r['status'] == 'ACHIEVED' and rcites & {'FRAME', 'VIEW', 'MOTION', 'EVENT', 'LOG', 'STATE', 'AUDIO', 'ASSET_EVENT'}:
            return 1.0
        # user decision 2026-11-11: after normal play AND every Direct Trigger round, a check that was really
        # tried (input sent / direct call ran) but whose expected behaviour never appeared in any event frame or
        # game log is FAIL (set by pipeline.score as _not_observed_fail); never-tried / tool faults stay None
        if verdict.get('_direct_clean_run') is True:   # Direct Trigger ran with a clean game log, no result frame
            return 0.5
        if verdict.get('_not_observed_fail') is True:
            return 0.0
        return None

    def aggregate(rows, credits):
        known = [credits[r['id']] for r in rows if credits.get(r['id']) is not None]
        return 100.0 * sum(known) / len(known) if known else None

    return SimpleNamespace(
        KEY=key, NAME=name, FORMAT='tiered', CLEAR=clear, RESULT_FROM_LOG=True,
        item_schema=lambda: tiered_schema(clear_label=clear, **schema_kwargs),
        credit=credit, aggregate=aggregate,
        STANDARD_FIELDS=base.STANDARD_FIELDS,
        STANDARD_PROMPT=_STANDARD_COMMON + '\n' + extra_standard,
        JUDGE_RULES=_COMMON_RULES + extra_rules + (OBJECT_RULES if key in ('import', 'texture') else ''))


_TRIGGER = {'triggered_observed': B}     # recording shows the feature was triggered (result may be unseen)
_MECH_SCHEMA = {'basic_extra': dict(_TRIGGER), 'result_extra': {'genuine_gameplay_result': B, 'causal_context_sufficient': B}}
_MECH_FLAGS = (_mechanic.BASIC_FLAGS, _mechanic.RESULT_FLAGS)
_GF_SCHEMA = {'basic_extra': {'correct_core_information': B, 'processing_proven': B, **_TRIGGER},
              'result_extra': {'correct_core_information': B, 'recognizable_and_usable': B,
                               'intended_communication_proven': B}}
_GF_FLAGS = (_gameness.BASIC_FLAGS, _gameness.RESULT_FLAGS)

METRICS = {
    'mechanic': _metric('mechanic', 'Mechanic', _mechanic, _MECH_SCHEMA, _MECH_FLAGS, _mechanic.CLEAR,
                        '\n[mechanic] The repaired mechanic outcome must actually occur on the correct target; animation or text cannot replace the actual effect.',
                        'Dimension: mechanic repair. Define the principal functional outcome of each repair goal.'),
    'gamefeel': _metric('gamefeel', 'Gamefeel', _gameness, _GF_SCHEMA, _GF_FLAGS, _gameness.CLEAR,
                        '\n[gamefeel] Feedback/UI/camera/guidance must visibly convey the intended information at the corresponding event or input; decorative animation does not count as the corresponding effect.',
                        'Dimension: gamefeel (input/event feedback, UI state, camera, guidance).'),
    'vfx': _metric('vfx', 'VFX', _gameness, _GF_SCHEMA, _GF_FLAGS, _gameness.CLEAR,
                   '\n[vfx] Visual effects must appear and end on the correct attachment/target under the required trigger conditions. Native particle components are not required; white-box placeholder effects can count. They must not change the mechanic outcome.',
                   'Dimension: visual effects; placeholder effects are acceptable, native particles are not required.'),
    'import': _metric('import', 'Import', _mechanic,
                      {**_MECH_SCHEMA, 'basic_extra': {**_TRIGGER, 'replacement_proven': B}},
                      _MECH_FLAGS, _mechanic.CLEAR,
                      '\n[import 2026-11-24] All five asset kinds (3d_object, scene/3d_scene, motion, audio, cg_video) use the highest supported 10/50/100 tier instead of binary scoring. '
                      'This section overrides the generic binary rules above and conflicting tiers, appearance gates, and the audio cap of 50 in older frozen standards. Asset identity, target interfaces, and required trigger timing remain binding. '
                      '10: actual authored implementation code establishes source_existence=EXISTS with line-numbered SRC citations. Comments, path names, or asset file existence alone do not prove interface replacement. '
                      '50: the target interface/slot is actually bound to or replaced with the specified asset. basic_function specifically assesses replacement integration: when identity and the correct target are clear and reachable real assignment or serialized binding is evidenced, '
                      'set replacement_proven=true, status=NORMAL, and correct_target/functional_effect_proven/no_basic_bug=true; the 100-tier presentation is not required. '
                      'Evidence may include line-numbered authored code and bound resources, import provenance, or runtime object/asset events. A loading function, similar name, path string, or file existence alone does not establish actual replacement. '
                      'triggered_observed only describes triggering in this run; lack of triggering does not erase proven replacement. Insufficient identity/binding evidence requires replacement_proven=false and UNOBSERVED. '
                      '100: after replacement is proven, actual gameplay achieves the asset-specific outcome below, with result_outcome=ACHIEVED and outcome flags true. Motion/CG must cite events and actual outcome frames from the same take. '
                      'Incorrect presentation, disabled sound, wrong timing, obvious deformation, and similar issues belong in result_outcome CONTRADICTED/NOT_PROVEN and diagnostics; they do not erase independently proven 50-tier replacement. Set basic_function=BUG only when the binding itself is wrong. '
                      'Tool failures are HARNESS_ERROR; do not invent product bugs from missing evidence. Retain 10 when source implementation exists but replacement is unproven. '
                      'Assess tier 100 by asset kind below; older frozen standards continue to constrain only asset identity, integration target, and trigger timing. '
                      'Assets must actually be imported into the engine and integrated into the corresponding target/slot. 3d_object: 10% requires source proving the asset is loaded and attached to the target; '
                      '50% requires source integration with the correct target and VIEW evidence of complete engine import (intact geometry and materials), or gameplay FRAME evidence showing it on the correct target; '
                      '100% requires source/FRAME proof of correct target integration and four-view VIEW silhouettes, proportions, and primary colors broadly matching REF images. '
                      'When UE four-view VIEW evidence is unavailable, compare actual gameplay FRAME evidence with REF and report insufficient view coverage; missing VIEW is not a product bug. '
                      'Judge appearance only against REF images; descriptive style/detail terms (such as low-poly or helmet lamp) are not additional penalty conditions. '
                      'Missing/broken geometry and clearly incorrect orientation or proportions are basic bugs. '
                      'scene/3d_scene: an in-game recorder VIEW or FRAME showing that the launched game scene is part of the scene asset suffices for ACHIEVED; the entire scene need not visually match REF. '
                      'motion: ASSET_EVENT shows playback triggered by the corresponding input/event (start, not immediately interrupted), '
                      'and same-take MOTION native gameplay sequences (or FRAME evidence) show natural playback on the actual game character. Record no obvious deformation when none is seen; only observed stretching/tearing limbs, T-poses, detached parts, or similar defects establish deformation. Standalone model displays or forced sampled poses cannot replace actual gameplay. A small character, dark image, or partial occlusion alone must not turn no obvious deformation into unverified. '
                      'cg_video, audio: ASSET_EVENT identifies this exact asset playing at the timing specified by the requirements '
                      '(audio may use output_rms_dbfs_next_1500ms to confirm actual sound output). Audio has no 50% cap: proven identity, timing, and actual output with no known bug permit ACHIEVED, without requiring visual frames to prove sound. '
                      'For cg_video, compare only the first actual playback frame and the final frame before natural ending. Compare only the first frame when input and game logs/source confirm intentional user skipping. stop_early alone does not prove skipping; abnormal interruption or missing endpoint frames cannot establish the outcome. '
                      'If import renaming prevents asset-ID-bound ASSET_EVENT evidence, raw events in the full LOG:T<k>:asset_events may be used, but cite authored source or import provenance explicitly linking that path to the target asset; similar motion names do not establish identity. Motion still requires same-take MOTION or FRAME evidence of actual gameplay. Missing events or insufficient identity mapping mean unverified, not a product bug.',
                      'Dimension: asset import and binding. For all five asset kinds: 10 is implementation code; '
                      '50 is the confirmed replacement/binding of the intended live slot to the specified asset, '
                      'independent of whether the final gameplay result succeeds; 100 is the type-specific achieved gameplay result. '
                      'File presence or a load/path string alone is not binding proof. basic_function describes replacement, '
                      'result_outcome describes final gameplay behaviour. 3d_object is judged from source wiring plus the in-engine '
                      'four-view render VIEW:<asset> against REF; scene / 3d_scene from the in-game shot showing part of the imported scene, without a whole-scene REF match; audio has no 50% cap; motion / cg_video / audio from the '
                      'recorder\'s ASSET_EVENT for that asset (triggered, at the declared moment) plus, for motion, the same take\'s native gameplay MOTION frames (or FRAME) showing natural playback. Record no obvious deformation when none is observed; require an actually observed obvious defect to judge deformation, and do not mark this criterion unverified solely for small characters, dim lighting or partial occlusion. Never use a staged model preview. For 3D appearance, use the reference image '
                      'as the sole visual target; description words such as low-poly or helmet lamp add no visual requirements. '
                      'Keep the asset identity and intended source binding, but do not turn descriptive prose into appearance gates.'),
    'texture': _metric('texture', 'Texture', _gameness, _GF_SCHEMA, _GF_FLAGS, _gameness.CLEAR,
                       '\n[texture] Evaluate only textures/materials of imported 3D assets. The baseline is SRCVIEW rendered from the original asset file in the same engine, lighting, and views, '
                       'compared with imported-engine VIEW renders. 10%: source or resources prove material/texture assignment. 50%: VIEW shows textures/materials correctly but consistency with'
                       ' SRCVIEW cannot be established sufficiently. 100%: VIEW clearly preserves SRCVIEW primary color regions, surface patterns, and material appearance. '
                       'Basic bugs include missing original textures after import, default gray/white/pink materials, wrong textures, or UV corruption absent from the original asset. '
                       'REF is contextual only and becomes the comparison reference only when SRCVIEW is missing. Do not assess integration position or motion.',
                       'Dimension: texturing of imported 3D objects / scenes: the in-engine render VIEW:<asset> is '
                       'compared with the render of the original asset file SRCVIEW:<asset> (same engine, light rig '
                       'and angles); REF is context. Lost / default / magenta materials, wrong texture or UV breakage '
                       'not present in the original are basic bugs.'),
}


def _game(rows):
    from .criteria import INPUTS
    for r in rows:
        for g in (p.name for p in INPUTS.iterdir() if p.is_dir()):
            if r['id'].startswith(g) or r['id'].startswith(g[:4] + '.'):
                return g
    return ''


def score(rows: list[dict], verdicts: dict) -> dict:
    """Per-dimension S_c and Cov_c; published once every check is judged. No total."""
    dims = {}
    for key in ORDER:
        mine = [r for r in rows if r['metric'] == key]
        if not mine:
            continue
        m, credits, unknown = METRICS[key], {}, []
        for r in mine:
            v = verdicts.get(r['id'])
            if v is None:
                continue
            try:
                credits[r['id']] = m.credit(r, v)
            except ValueError as exc:            # HARNESS_ERROR / contradictory verdict -> Unknown
                credits[r['id']] = None
                unknown.append({'id': r['id'], 'reason': str(exc)})
        judged = len(credits)
        known = sum(c is not None for c in credits.values())
        complete = judged == len(mine)
        s = m.aggregate(mine, credits)
        dims[key] = {'name': m.NAME, 'checks': len(mine), 'judged': judged, 'known': known,
                     'S': round(s, 2) if complete and s is not None else None,
                     'Cov': round(known / len(mine), 4), 'published': complete,
                     'unknown': unknown, 'credits': credits}
    if 'import' in dims:
        dims['import']['scoring_policy'] = IMPORT_POLICY
    complete = all(d['published'] for d in dims.values())
    return {'version': VERSION, 'complete': complete, 'total': None, 'dimensions': dims,
            'missing_verdicts': [r['id'] for r in rows if r['id'] not in verdicts]}
