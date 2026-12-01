"""Actual native-asset evidence, isolated from orchestration and judge models."""
from __future__ import annotations
import base64
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path
import subprocess
from typing import Any


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024*1024), b''):
            digest.update(block)
    return digest.hexdigest()


def file_evidence(id: str, kind: str, path: Path, **extra: Any) -> dict:
    return dict(id=id, kind=kind, path=str(path.resolve()), sha256=sha256(path),
                status='ready', **extra)


def run_tool(args: list[str], timeout: float = 180) -> subprocess.CompletedProcess:
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f'{Path(args[0]).name} failed: {result.stderr[-800:]}')
    return result


def render_object(path: Path, out: Path, *, renderer: Path, playwright_root: Path,
                  browser: str | None = None, preset: str = "object") -> tuple[dict, list[dict]]:
    args = ['node', str(renderer), str(path), str(out), str(playwright_root)]
    args.extend([browser or "", preset])
    run_tool(args, timeout=240)
    info = json.loads((out/'render.json').read_text())
    evidence = [file_evidence('obj_'+v['id'], 'render', out/v['filename'],
                  azimuth_deg=v['azimuth_deg'], elevation_deg=v['elevation_deg'],
                  zoom=v.get('zoom',1), target_native=v.get('target_native',[0,0,0]),
                  description='Native GLB, original textures/materials; fixed lighting/camera')
                for v in info['views']]
    facts = dict(info['facts'], render_protocol=dict(browser=info['browser'], lighting=info['lighting']))
    # Raw structural diagnostics may be unavailable for compressed/strided meshes.
    # Renderer facts above use decoded, scene-transformed geometry.
    from operators.gen_3d_object.metrics import probe_glb
    try:
        raw = probe_glb(path)
        facts['structure'] = {k:raw[k] for k in ('delivered', 'missing_textures', 'missing_buffers','dependency_errors','decode_error') if k in raw}
    except (ValueError, IndexError, TypeError, KeyError) as exc:
        facts['structure'] = dict(probe_status='unsupported', error=type(exc).__name__,
            note='Metadata probe failed; native textured renderer decoded successfully. Do not infer corruption.')
    evidence.append(file_evidence('object_probe', 'objective', out/'render.json', description='Decoded scene geometry/material counts. Native units are NOT calibrated meters.'))
    return facts, evidence


def audio_evidence(path: Path, out: Path) -> tuple[dict, list[dict]]:
    from operators.gen_audio.metrics.signal import load_wave, signal_quality
    out.mkdir(parents=True, exist_ok=True)
    facts = signal_quality(load_wave(path))
    if not facts.get('raw', {}).get('format_valid'):
        raise ValueError('audio PCM decode failed: '+str(facts.get('errors')))
    duration = facts['raw'].get('duration_sec')
    if duration is None or duration <= 0 or duration > 120:
        raise ValueError('judge audio protocol requires 0 < duration <= 120s; no silent truncation')
    target = out/'judge_audio.wav'
    run_tool(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(path),
              '-vn', '-ac', '1', '-ar', '24000', '-c:a', 'pcm_s16le', str(target)])
    if target.stat().st_size > 10*1024*1024:
        raise ValueError('audio input exceeds 10MB protocol cap')
    return facts, [file_evidence('audio_full', 'audio', target,
        description='Full untrimmed audio, decoded to 24kHz mono PCM16 for judge; objective signal metrics from original')]


def video_evidence(path: Path, out: Path, *, frame_count: int = 16) -> tuple[dict, list[dict]]:
    from operators.gen_cg_video.metrics.probe import ffprobe_video
    probe = ffprobe_video(path)
    facts = asdict(probe); facts['path'] = str(path)
    facts['ffprobe_version'] = run_tool(['ffprobe','-version']).stdout.splitlines()[0]
    if not probe.probe_ok or not probe.duration_sec or probe.duration_sec <= 0:
        raise ValueError('video decode/probe failed: '+probe.error)
    if not 4 <= frame_count <= 64:
        raise ValueError('frame_count must be 4..64')
    out.mkdir(parents=True, exist_ok=True)
    frames = []
    # Uniform base plus deterministic cut-adjacent frames; never select for quality.
    import re
    cut_scan=run_tool(['ffmpeg','-nostdin','-v','info','-i',str(path),'-vf',
        "select='gt(scene,0.30)',showinfo",'-frames:v','4','-an','-f','null','-'])
    cuts=[float(t) for t in re.findall(r'pts_time:([0-9.]+)',cut_scan.stderr)][:4]
    last_time=max(0,probe.duration_sec-1/(probe.fps or 25))
    timestamps={round(min(last_time,probe.duration_sec*(i+0.5)/frame_count),6):'uniform' for i in range(frame_count)}
    for t in cuts:
        for dt in (-0.10,0.10):
            timestamps.setdefault(round(max(0,min(last_time,t+dt)),6),'cut_adjacent')
    for i,(timestamp,origin) in enumerate(sorted(timestamps.items())):
        target = out/f'frame_{i:03d}.png'
        run_tool(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-ss', f'{timestamp:.6f}',
                  '-i', str(path), '-frames:v', '1', '-vf', 'scale=960:960:force_original_aspect_ratio=decrease', str(target)])
        frames.append(file_evidence(f'cg_frame_{i:03d}', 'frame', target, timestamp_sec=round(timestamp,6),sampling_origin=origin))
    # One labelled contact sheet per eight frames; original frames are also retained.
    from PIL import Image, ImageDraw
    evidence = []
    for start in range(0, len(frames), 8):
        group = frames[start:start+8]
        sheet = Image.new('RGB', (1280, math.ceil(len(group)/4)*210), '#20242a')
        draw = ImageDraw.Draw(sheet)
        for j, f in enumerate(group):
            with Image.open(f['path']) as image:
                image = image.convert('RGB'); image.thumbnail((320,180))
                x,y = (j%4)*320,(j//4)*210
                sheet.paste(image,(x+(320-image.width)//2,y+(180-image.height)//2))
                draw.text((x+5,y+183), f"{f['id']}   t={f['timestamp_sec']:.3f}s", fill='white')
        target = out/f'contact_{start//8:02d}.png'; sheet.save(target)
        evidence.append(file_evidence(f'cg_sheet_{start//8:02d}', 'contact_sheet', target,
                         frames=[{k:f[k] for k in ('id','timestamp_sec','sha256')} for f in group]))
    facts['sampling'] = dict(method='equal_time_midpoints_plus_cut_adjacent', count=len(frames),uniform_count=frame_count,cut_threshold=0.30,cut_limit=4,cut_timestamps=cuts,task_event_windows='Uniform full-duration coverage; no source-authored timestamps available',
        interval_sec=probe.duration_sec/frame_count, continuous_video_seen=False,
        temporal_quality='UNKNOWN: still screenshots cannot validate inter-frame continuity')
    from operators.gen_cg_video.metrics.probe import flicker_proxy
    facts['frame_difference_proxy']=flicker_proxy(frames)
    import numpy as np
    facts['sampled_black_frame_fraction']=sum(float(np.asarray(Image.open(f['path']).convert('RGB')).mean())<5 for f in frames)/len(frames)
    facts['black_frame_rule']='sample mean RGB < 5/255; diagnostic only, no frozen intent-aware verdict'
    # Original frame records are in evidence manifest; only contact sheets sent as image inputs.
    evidence += frames
    for i in sorted({0,len(frames)//3,2*len(frames)//3,len(frames)-1}):
        f = frames[i]
        evidence.append(dict(f, id=f'cg_detail_{i:03d}', kind='detail_frame',
            description='Deterministic full-size still for visual-quality inspection; same source frame as contact sheet'))
    return facts, evidence


def reference_evidence(rubric: dict, root: Path, out: Path) -> list[dict]:
    """Bind only actual frozen references; verify before making a resized PNG."""
    from PIL import Image
    rows = []
    for i, ref in enumerate(rubric.get('references', [])):
        path = (root/ref['path']).resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError('reference path outside workspace')
        id = 'reference_'+str(i)
        if not path.is_file():
            rows.append(dict(id=id, kind='reference', status='missing', source_path=ref['path']))
            continue
        if sha256(path) != ref.get('sha256'):
            rows.append(dict(id=id, kind='reference', status='hash_mismatch', source_path=ref['path']))
            continue
        target = out/f'{id}.png'
        try:
            with Image.open(path) as im:
                im = im.convert('RGB'); im.thumbnail((1024,1024)); im.save(target)
        except (OSError, ValueError):
            rows.append(dict(id=id, kind='reference', status='decode_error', source_path=ref['path']))
            continue
        rows.append(file_evidence(id, 'reference', target, source_path=ref['path'], source_sha256=ref['sha256'], description='Frozen INPUT reference, not generated output'))
    return rows


def image_payload(evidence: list[dict]) -> list[str]:
    selected = [e for e in evidence if e.get('status') == 'ready' and
                e['kind'] in {'render','reference','contact_sheet','detail_frame'}]
    # Prompt lists evidence records in exactly this image order.
    return [base64.b64encode(Path(e['path']).read_bytes()).decode('ascii') for e in selected]


def pbr_evidence(path: Path, out: Path) -> tuple[dict, dict]:
    """Container material facts, not an image-based guess of PBR/engine readiness."""
    import struct
    with path.open('rb') as stream:
        header = stream.read(20)
        if len(header) != 20 or header[:4] != b'glTF' or header[16:20] != b'JSON':
            raise ValueError('unsupported GLB JSON container')
        document = json.loads(stream.read(struct.unpack('<I', header[12:16])[0]))
    materials = document.get('materials', [])
    used = sorted({p['material'] for mesh in document.get('meshes', []) for p in mesh.get('primitives', []) if 'material' in p})
    facts = dict(materials=materials, primitive_material_indices=used,
                 texture_count=len(document.get('textures', [])),
                 pbr_textured=bool(used) and all(i < len(materials) and 'KHR_materials_unlit' not in materials[i].get('extensions', {}) and
                    isinstance(materials[i].get('pbrMetallicRoughness', {}).get('baseColorTexture', {}).get('index'), int) and
                    0 <= materials[i]['pbrMetallicRoughness']['baseColorTexture']['index'] < len(document.get('textures', [])) for i in used),
                 rule='Explicit used metallic-roughness PBR base-color texture bindings; dependencies checked separately. No visual/engine inference.')
    target = out/'material_probe.json';target.write_text(json.dumps(facts, indent=2))
    return facts, file_evidence('material_probe', 'objective', target)


def temporal_video_evidence(path: Path, out: Path, facts: dict) -> list[dict]:
    """Augment the existing recorder-free MP4 evidence. Same fixed rule for all clips.

    Decode every source frame, but judge only finite native-consecutive windows.
    Decode diagnostics never imply intent-aware perceptual/semantic success.
    """
    import subprocess
    import numpy as np
    from PIL import Image, ImageDraw
    duration = facts['duration_sec'];fps = facts['fps']
    if not fps or not 0 < duration <= 120:
        raise ValueError('bounded temporal protocol requires 0 < duration <= 120s and native fps')
    probe = json.loads(run_tool(['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)]).stdout)
    probe_path = out/'container_probe.json';probe_path.write_text(json.dumps(probe, indent=2))
    evidence = [file_evidence('container_probe', 'objective', probe_path)]
    tracks = [s for s in probe['streams'] if s.get('codec_type') == 'audio']
    facts['audio_stream_count'] = len(tracks)
    # Small raw diagnostics stream; full decode is bounded at 120s, never full-resolution in RAM.
    decoded = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', str(path), '-map', '0:v:0',
                              '-vf', 'scale=32:32,format=gray', '-fps_mode', 'passthrough', '-an', '-f', 'rawvideo', '-'],
                             capture_output=True, timeout=180)
    if decoded.returncode or decoded.stderr.strip() or not decoded.stdout or len(decoded.stdout)%1024:
        raise ValueError('full-frame video decode failed: '+decoded.stderr.decode(errors='replace')[-800:])
    frames = np.frombuffer(decoded.stdout, dtype=np.uint8).reshape(-1,1024)
    diffs = np.abs(np.diff(frames.astype(float), axis=0)).mean(axis=1)
    diagnostic = dict(full_decode_verified=True, decoded_frame_count=len(frames),
        low_resolution='32x32 gray statistics after full source decode',
        repeated_adjacent_fraction=float((diffs==0).mean()) if len(diffs) else 0,
        mean_absolute_frame_change=float(diffs.mean()) if len(diffs) else 0,
        mean_luminance_by_frame=frames.mean(axis=1).tolist(),
        interpretation='Diagnostics only: static shots and cuts are not automatic quality failures.')
    facts['full_decode_verified'] = True
    target=out/'full_decode.json';target.write_text(json.dumps(diagnostic, indent=2))
    evidence.append(file_evidence('full_decode', 'objective', target))
    count = min(12, len(frames))
    starts = sorted({0, max(0,(len(frames)-count)//2), max(0,len(frames)-count)})
    windows=[]
    for n, start in enumerate(starts):
        folder = out/f'window_{n:02d}';folder.mkdir()
        # Frame-index select avoids approximate seeking; no resampling/omitted frames within window.
        run_tool(['ffmpeg','-nostdin','-v','error','-y','-i',str(path),'-vf',
                  f'select=between(n\\,{start}\\,{start+count-1}),scale=480:270:force_original_aspect_ratio=decrease',
                  '-fps_mode','passthrough','-frames:v',str(count),str(folder/'frame_%03d.png')])
        files=sorted(folder.glob('frame_*.png'))
        if len(files)!=count:raise ValueError('incomplete temporal window decode')
        sheet=Image.new('RGB',(1920,math.ceil(count/4)*300),'#20242a');draw=ImageDraw.Draw(sheet);records=[]
        for j, file in enumerate(files):
            idx=start+j; t=idx/fps
            with Image.open(file) as image:sheet.paste(image,((j%4)*480,(j//4)*300))
            draw.text(((j%4)*480+5,(j//4)*300+273),f'frame {idx} t={t:.4f}s',fill='white')
            rec=file_evidence(f'window_{n}_frame_{idx}', 'temporal_frame',file,frame_index=idx,timestamp_sec=t)
            records.append(rec);evidence.append(rec)
        target=out/f'window_{n:02d}.png';sheet.save(target)
        window=dict(start_sec=start/fps,end_sec=(start+count)/fps,frame_start=start,frame_end=start+count-1,
                    native_fps=fps,consecutive=True,frame_count=count)
        windows.append(window)
        evidence.append(file_evidence(f'cg_window_{n}', 'temporal_sheet',target,frames=records,timewindow=window,
                                      scope='Native consecutive frames ONLY within this finite window, not full-clip smoothness.'))
    facts['temporal_windows']=windows
    facts['temporal_rule']='12 native consecutive frames at start/middle/end; uniform full-duration context retained; no score-conditioned selection'
    facts['audio_evidence_status']='ABSENT' if not tracks else 'AVAILABLE_NOT_YET_EXTRACTED'
    if tracks:
        try:
            # One full untrimmed input per actual track, never assume stream 0 is all sound.
            for n, track in enumerate(tracks):
                folder=out/f'audio_track_{n}';folder.mkdir()
                extracted=folder/'source.wav'
                run_tool(['ffmpeg','-nostdin','-v','error','-xerror','-y','-i',str(path),'-map',f'0:{track["index"]}',
                          '-vn','-ac','1','-ar','24000','-c:a','pcm_s16le',str(extracted)])
                af, ae=audio_evidence(extracted,folder)
                for e in ae:
                    e.update(id=f'audio_track_{n}',source_stream_index=track['index'],source_video_sha256=sha256(path),
                             timewindow={'start_sec':float(track.get('start_time',0)), 'end_sec':float(track.get('start_time',0))+af['raw']['duration_sec']})
                    evidence.append(e)
            facts['audio_evidence_status']='DELIVERABLE'
        except Exception as exc:
            facts['audio_evidence_status']='EXTRACTION_ERROR'
            facts['audio_evidence_error']=str(exc)[:800]
    return evidence
