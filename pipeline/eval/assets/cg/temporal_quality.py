"""Full-decode, full-pair motion-compensated temporal PROXIES (not VBench)."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import subprocess
import time

from pipeline.eval.assets.judges.quality_normalization import temporal_score

SPEC = dict(version='full-frame-farneback-temporal.v1', max_side=512, fps='native, no temporal subsampling',
    flow=dict(pyr_scale=0.5, levels=3, winsize=21, iterations=3, poly_n=5, poly_sigma=1.2, flags=0),
    consistency='inbounds and ||forward + remapped_backward|| <= 1 + .05*||forward||',
    mask_policy='If consistent mask covers <25%, use ALL inbounds pixels; if inbounds <25%, use unwarped all-pixel residual. Never drop bad pairs.',
    cuts='Histogram distance and raw changes are diagnostics only; suspected cuts remain in score.',
    limitations='Local flow/brightness proxies, not action correctness, identity, physics, semantic motion quality or official VBench. Intentional cuts/exposure changes can lower score; static/frozen video can score well, duplicate rate reported separately.')


def pair_measurement(previous, current):
    import cv2
    import numpy as np
    a, b = cv2.cvtColor(previous, cv2.COLOR_RGB2GRAY), cv2.cvtColor(current, cv2.COLOR_RGB2GRAY)
    flow = cv2.calcOpticalFlowFarneback(a, b, None, **SPEC['flow'])
    reverse = cv2.calcOpticalFlowFarneback(b, a, None, **SPEC['flow'])
    y, x = np.mgrid[:a.shape[0], :a.shape[1]].astype(np.float32)
    xx, yy = x + flow[..., 0], y + flow[..., 1]
    inside = (xx >= 0) & (xx <= a.shape[1]-1) & (yy >= 0) & (yy <= a.shape[0]-1)
    reverse_at = cv2.remap(reverse, xx, yy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    norm = np.linalg.norm(flow, axis=2)
    mask = inside & (np.linalg.norm(flow + reverse_at, axis=2) <= 1 + .05 * norm)
    reliable_fraction = float(mask.mean())
    mode = 'forward_backward_consistent'
    if mask.mean() < .25:
        mask = inside
        mode = 'fallback_inbounds'
    warped = cv2.remap(current, xx, yy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    warped_gray = cv2.remap(b, xx, yy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    if mask.mean() < .25:
        mask = np.ones_like(inside)
        warped, warped_gray, mode = current, b, 'fallback_unwarped_all'
    residual = (warped.astype(np.float32)-previous.astype(np.float32)) / 255.0
    luma = (warped_gray.astype(np.float32)-a.astype(np.float32)) / 255.0
    raw_change = float(np.abs(current.astype(np.float32)-previous.astype(np.float32)).mean()/255)
    hist_a = cv2.calcHist([a], [0], None, [32], [0, 256]); hist_b = cv2.calcHist([b], [0], None, [32], [0, 256])
    cv2.normalize(hist_a, hist_a, alpha=1, norm_type=cv2.NORM_L1); cv2.normalize(hist_b, hist_b, alpha=1, norm_type=cv2.NORM_L1)
    return dict(warp_error=float(np.abs(residual[mask]).mean()), signed_luma_error=float(luma[mask].mean()),
                raw_frame_l1=raw_change, mean_flow_px=float(norm.mean()), reliable_fraction=reliable_fraction,
                used_fraction=float(mask.mean()), mask_mode=mode, duplicate=bool(np.array_equal(previous, current)),
                histogram_distance=float(cv2.compareHist(hist_a, hist_b, cv2.HISTCMP_BHATTACHARYYA)))


def read_exact(stream, count):
    data = bytearray()
    while len(data) < count:
        block = stream.read(count - len(data))
        if not block:
            break
        data.extend(block)
    return bytes(data)


def measure_video(path: Path, folder: Path, timeout=900):
    import cv2
    import numpy as np
    folder.mkdir(parents=True, exist_ok=True)
    cv2.setNumThreads(2)
    command = ['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_frames', '-show_streams',
               '-show_entries', 'frame=best_effort_timestamp_time:stream=width,height', '-of', 'json', str(path)]
    probe = subprocess.run(command, capture_output=True, text=True, check=True, timeout=timeout)
    info = json.loads(probe.stdout)
    if probe.stderr.strip():
        raise ValueError('ffprobe reported decode errors: '+probe.stderr[-400:])
    (folder/'probe.json').write_text(probe.stdout)
    frames = info['frames']; timestamps = [float(f['best_effort_timestamp_time']) for f in frames]
    if len(frames) < 3 or any(b <= a for a,b in zip(timestamps, timestamps[1:])):
        raise ValueError('Need >=3 frames with strictly increasing actual PTS')
    stream = info['streams'][0]; ratio = min(1.0, SPEC['max_side']/max(stream['width'],stream['height']))
    width, height = max(1, round(stream['width']*ratio)), max(1, round(stream['height']*ratio))
    args = ['ffmpeg','-v','error','-nostdin','-xerror','-i',str(path),'-map','0:v:0','-an','-sn','-dn',
            '-vf',f'scale={width}:{height}:flags=area','-fps_mode','passthrough','-f','rawvideo','-pix_fmt','rgb24','pipe:1']
    pairs=[]; count=0; previous=None; h=hashlib.sha256(); started=time.monotonic()
    with (folder/'decode.stderr').open('wb') as err:
        proc=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=err)
        try:
            while True:
                if time.monotonic()-started > timeout:
                    raise TimeoutError('bounded temporal decode/measurement budget exceeded')
                raw=read_exact(proc.stdout,width*height*3)
                if not raw:break
                if len(raw)!=width*height*3:raise ValueError('partial decoded frame')
                h.update(raw); current=np.frombuffer(raw,dtype=np.uint8).reshape(height,width,3)
                if previous is not None:
                    m=pair_measurement(previous,current)
                    m.update(pair_index=count-1,start_sec=timestamps[count-1],end_sec=timestamps[count])
                    pairs.append(m)
                previous=current;count+=1
            rc=proc.wait(timeout=30)
            if rc:raise ValueError('ffmpeg full decode failed; see decode.stderr')
        finally:
            if proc.poll() is None:proc.kill();proc.wait()
            proc.stdout.close()
    if (folder/'decode.stderr').read_text().strip():raise ValueError('ffmpeg reported decode errors')
    if count!=len(frames) or len(pairs)!=count-1:raise ValueError('not all original frames/pairs were measured')
    warp=float(np.mean([p['warp_error'] for p in pairs]))
    flicker_values=[abs(b['signed_luma_error']-a['signed_luma_error']) for a,b in zip(pairs,pairs[1:])]
    flicker=float(np.mean(flicker_values))
    result=dict(status='OK',protocol=SPEC,frame_count=count,expected_frame_count=len(frames),pair_count=len(pairs),
        triple_count=len(flicker_values),coverage=100.0,spatial_resolution=[width,height],decoded_RGB_sha256=h.hexdigest(),
        original_pts=timestamps,warp_error=warp,flicker=flicker,quality=temporal_score(warp,flicker),pairs=pairs,
        duplicate_pair_ratio=sum(p['duplicate'] for p in pairs)/len(pairs),
        suspected_cut_indices=[p['pair_index'] for p in pairs if p['histogram_distance']>.5 and p['raw_frame_l1']>.15],
        suspected_cuts_excluded=0,commands=[command,args],opencv_version=cv2.__version__,
        ffmpeg_version=subprocess.run(['ffmpeg','-version'],capture_output=True,text=True,check=True).stdout.splitlines()[0])
    return result
