"""Full-duration audio quality listening, separate from semantic/game alignment."""
from __future__ import annotations
import base64
import json
from pathlib import Path
import subprocess
import wave

from pipeline.eval.assets.support.evidence import sha256
from ..support.common import safe_error
from pipeline.eval.assets.judges.quality_normalization import finite, mean_complete, signal_score

BASE_CRITERIA = {
    'timbre_fidelity': 'Audible timbre has convincing, resolved texture for what is actually heard; do not require a particular requested source or style, and allow intentionally synthetic game sounds.',
    'artifact_freedom': 'Freedom from unintended hiss, codec grit, digital buzz, clipping or synthesis residue. Deliberate mechanical/rain/impact textures are not automatically noise.',
    'temporal_integrity': 'No unintended clicks, dropouts, abruptly chopped tails or broken transitions anywhere in the complete clip. Deliberate short impacts, transients and pauses are allowed.',
    'dynamic_clarity': 'Foreground and background remain perceptually clear with controlled dynamics, without destructive overload, unintentional masking or pumping. Not a loudness-target test.',
    'texture_stability': 'No unintended metallic warble, phasing, unstable pitch or changing timbre of sustained sounds; intentional motion and evolving textures are allowed.',
}
SPEECH_CRITERIA = {
    'speech_intelligibility': 'If speech is actually audible, rate phonetic clarity, not transcript/prompt accuracy. If not audible, N_A.',
    'voice_naturalness': 'If speech is audible, rate natural articulation and prosody with no unintended robotic discontinuities; allow intended character processing. If no speech, N_A.',
}
ANCHORS = {'1':'Severe and pervasive defect; unusable in this quality dimension.',
           '2':'Prominent repeated defects that substantially distract.',
           '3':'Audible moderate defects but partly usable.',
           '4':'Mostly clean and convincing with minor defects.',
           '5':'Consistently clean/convincing for the audible material; no meaningful observed defect.'}
RUBRIC = dict(version='full-audio-quality-listening.v1',criteria=BASE_CRITERIA,speech_criteria=SPEECH_CRITERIA,
    anchors=ANCHORS,weights='equal per applicable item; no speech => two speech items N_A, NOT zero',
    scope='complete untrimmed waveform; NOT content accuracy, game style, engine triggering, binaural/spatial correctness or reference similarity',
    listening_channel='full 24kHz mono PCM16 standardized from native track; cannot establish stereo/spatial quality; native per-channel signal audit retained')


def prepare_audio(source: Path, folder: Path, stream_index=None):
    """Decode all samples, preserve native rate/channels for objective facts."""
    import numpy as np
    from operators.gen_audio.metrics.signal import AudioData, load_wave, signal_quality
    folder.mkdir(parents=True,exist_ok=True)
    info_cmd=['ffprobe','-v','error','-show_streams','-of','json',str(source)]
    info=json.loads(subprocess.run(info_cmd,capture_output=True,text=True,check=True,timeout=120).stdout)
    streams=[s for s in info['streams'] if s['codec_type']=='audio' and (stream_index is None or s['index']==stream_index)]
    if len(streams)!=1:raise ValueError('Explicit unique audio stream required')
    s=streams[0]; mapping=f'0:{s["index"]}'
    native=folder/'native_full.wav'; judge=folder/'listen_full.wav'
    # PCM32 limits quantization loss when transcoding compressed/float input.
    cmds=[['ffmpeg','-v','error','-nostdin','-xerror','-y','-i',str(source),'-map',mapping,'-vn','-c:a','pcm_s32le',str(native)],
          ['ffmpeg','-v','error','-nostdin','-xerror','-y','-i',str(native),'-map','0:a:0','-ac','1','-ar','24000','-c:a','pcm_s16le',str(judge)]]
    for cmd in cmds:
        p=subprocess.run(cmd,capture_output=True,text=True,timeout=240)
        if p.returncode or p.stderr.strip():raise ValueError('full audio decode failed: '+p.stderr[-400:])
    audio=load_wave(native)
    if not audio.format_valid and 'unknown format' in audio.error:
        # Python <3.12 wave cannot read ffmpeg's PCM32 WAVE_FORMAT_EXTENSIBLE
        # header. Decode the same full native file, preserving channels/rate.
        cmd=['ffmpeg','-v','error','-nostdin','-xerror','-i',str(native),
             '-map','0:a:0','-f','f32le','-c:a','pcm_f32le','pipe:1']
        decoded=subprocess.run(cmd,capture_output=True,check=True,timeout=240)
        if decoded.stderr.strip():raise ValueError('native PCM32 decode reported errors')
        channels=int(s['channels']);rate=int(s['sample_rate'])
        samples=np.frombuffer(decoded.stdout,dtype='<f4').copy()
        if not samples.size or samples.size%channels or not np.isfinite(samples).all():
            raise ValueError('invalid full native PCM32 decode')
        samples=samples.reshape(-1,channels).T
        audio=AudioData(path=native,sample_rate=rate,channels=channels,sample_width=4,
            duration_sec=samples.shape[1]/rate,samples=samples,format_valid=True)
        cmds.append(cmd)
    signal=signal_quality(audio); raw=signal['raw']
    if not raw.get('format_valid') or audio.duration_sec<=0:raise ValueError('empty/invalid native decoded audio')
    raw['channel_dc_offsets']=[float(v) for v in audio.samples.mean(axis=1)]
    raw['max_channel_abs_dc']=max(abs(v) for v in raw['channel_dc_offsets'])
    with wave.open(str(judge),'rb') as wav:
        frames=wav.getnframes();duration=frames/wav.getframerate()
    if abs(duration-audio.duration_sec)>max(2/24000,2/audio.sample_rate):raise ValueError('listen waveform was truncated/resampled incorrectly')
    return dict(status='READY',source=dict(path=str(source),sha256=sha256(source),stream_index=s['index']),
        native=dict(path=str(native),sha256=sha256(native),sample_count=audio.samples.shape[1],sample_rate=audio.sample_rate,channels=audio.channels,duration_sec=audio.duration_sec),
        listening=dict(path=str(judge),sha256=sha256(judge),sample_count=frames,sample_rate=24000,channels=1,duration_sec=duration,start_sec=0.0,end_sec=duration,trimmed=False),
        raw_signal=raw,signal_quality=signal_score(raw),commands=cmds,source_stream=s)


def prompt_for(duration):
    return ('You are assessing intrinsic audio quality. Actually listen to the COMPLETE attached waveform from its first to last sample. '
        'No asset filename, task description, requested text, reference, or game style is a listening observation. '
        'Do not award/penalize semantics, event coverage, duration compliance, voice identity, style matching or runtime usability. '
        'All ratings need audible evidence; if unobservable mark UNVERIFIED, not a default score. '
        'The standardized input is mono, so do not claim stereo/spatial verification. '
        f'Complete attached duration: {duration:.9f} seconds. Return ONLY JSON matching: '
        '{"heard_audio":true,"has_speech":boolean,"summary":"what is actually audible and overall quality",'
        '"listening_scope":{"start_sec":0,"end_sec":'+str(duration)+'},'
        '"criteria":[{"id":"each rubric id exactly once","status":"RATED|UNVERIFIED|N_A",'
        '"rating":"integer 1..5 only when RATED, otherwise null","reason":"audible quality evidence",'
        '"segments":[{"start_sec":0,"end_sec":0.1,"observation":"audible evidence"}]}]}. '
        'Include all five base criteria and both speech criteria. N_A permitted ONLY for speech criteria when has_speech=false. '
        'If no defects are heard, explicitly say so and cite the observed interval; do not invent defects to spread scores. '
        'Rubric: '+json.dumps(RUBRIC,ensure_ascii=False))


def validate_listening(payload, duration):
    if payload.get('heard_audio') is not True or type(payload.get('has_speech')) is not bool:
        raise ValueError('real audio observation flags required')
    scope=payload.get('listening_scope',{})
    if not finite(scope.get('start_sec')) or abs(scope['start_sec'])>1e-5 or not finite(scope.get('end_sec')) or abs(scope['end_sec']-duration)>.02:
        raise ValueError('not a full-duration listening response')
    items=payload.get('criteria',[]); expected=set(BASE_CRITERIA)|set(SPEECH_CRITERIA)
    if len(items)!=len(expected) or {i.get('id') for i in items}!=expected:raise ValueError('quality criterion set mismatch')
    scores=[]
    for c in items:
        if c.get('status')=='N_A':
            if c['id'] not in SPEECH_CRITERIA or payload['has_speech'] or c.get('rating') is not None:raise ValueError('invalid N_A')
            continue
        if c['id'] in SPEECH_CRITERIA and not payload['has_speech']:raise ValueError('no-speech criterion must be N_A')
        if c.get('status') not in {'RATED','UNVERIFIED'} or not isinstance(c.get('reason'),str) or not c['reason'].strip():raise ValueError('missing audible rationale')
        if c['status']=='UNVERIFIED':
            if c.get('rating') is not None:raise ValueError('unverified cannot have rating')
            scores.append(None);continue
        if type(c.get('rating')) is not int or not 1<=c['rating']<=5:raise ValueError('invalid ordinal rating')
        if not c.get('segments'):raise ValueError('timestamped listening observation required')
        for seg in c['segments']:
            a,b=seg.get('start_sec'),seg.get('end_sec')
            if not finite(a) or not finite(b) or not 0<=a<b<=duration+.02 or not seg.get('observation'):raise ValueError('invalid evidence interval')
        scores.append(25*(c['rating']-1))
    value=mean_complete(scores)
    return dict(status='OK' if value is not None else 'UNVERIFIED',score=value,applicable_items=len(scores),
                rated_items=sum(v is not None for v in scores),coverage=100*sum(v is not None for v in scores)/len(scores),response=payload)


def listen(packet, folder, judge, budget, immutable, read_json):
    """Persist each real request/response. No copying prior semantic/quality verdicts."""
    folder.mkdir(parents=True,exist_ok=True)
    destination=folder/'result.json'
    if destination.exists():return read_json(destination)
    path=Path(packet['listening']['path']); expected=packet['listening']['sha256']
    if sha256(path)!=expected:raise ValueError('listening waveform hash changed')
    duration=packet['listening']['duration_sec']; prompt=prompt_for(duration)
    immutable(folder/'input.json',dict(rubric=RUBRIC,listening=packet['listening'],prompt=prompt,actual_audio_attached=True,model=judge.model))
    # Bounded retry only for malformed/service responses; never retry a valid low score.
    for index in (1,2):
        call=folder/f'call_{index:02}';call.mkdir(exist_ok=True)
        if (call/'accepted.json').exists():
            result=read_json(call/'accepted.json');immutable(destination,result);return result
        if (call/'error.json').exists():continue
        # A crash after request start is ambiguous: preserve it and don't resend this call.
        if (call/'request.json').exists():
            immutable(call/'error.json',dict(status='AMBIGUOUS_INTERRUPTED_CALL',reason='request started without a durable response; no silent replay'))
            continue
        budget.acquire()
        immutable(call/'request.json',dict(input_sha256=expected,full_duration_sec=duration,actual_input_audio=True))
        try:
            response=judge.judge(prompt=prompt,audio_b64=[('wav',base64.b64encode(path.read_bytes()).decode())])
            (call/'raw_response.txt').write_text(response.text)
            immutable(call/'provenance.json',response.provenance)
            result=validate_listening(json.loads(response.text),duration)
            immutable(call/'accepted.json',result);immutable(destination,result);return result
        except Exception as exc:
            # Existing provider redacts credentials; don't serialize payloads/headers.
            immutable(call/'error.json',dict(status='JUDGE_ERROR',error_type=type(exc).__name__,reason=safe_error(exc)))
    result=dict(status='UNVERIFIED',score=None,reason='bounded audio quality calls did not yield a validated response; see call audit')
    immutable(destination,result);return result
