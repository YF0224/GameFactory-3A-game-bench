"""Read-only projection of per-asset results into exactly three score columns."""
from __future__ import annotations
import argparse, csv, json
from pathlib import Path

def _num(x): return x if isinstance(x,(int,float)) and not isinstance(x,bool) else None

def project_score(path):
 d=json.loads(path.read_text()); c=d.get('columns') or {}; i=c.get('input') or {}; s=c.get('style') or {}; q=c.get('quality') or {}; scope=d.get('scope'); iv=i.get('score'); sv=s.get('score'); qv=q.get('score'); details=[]
 if scope in ('obj','scene'):
  if d.get('input_mode') == 'image_to_3d':
   iv_raw=iv; iv=None
  elif _num(iv) is not None: iv=round(100*iv,4)
  if _num(sv) is not None: sv=round(25*sv,4)
  pal=s.get('palette') or {}
  if pal.get('weighted_mean_deltaE2000') is not None: details.append(f"Palette Delta-E2000={pal['weighted_mean_deltaE2000']:.3f} (lower is closer)")
  im=i.get('metrics') or {}
  if im.get('dinov2_cosine_max') is not None: details.append(f"Reference-image DINO cosine={im['dinov2_cosine_max']:.4f}, best view={im.get('best_view')}")
  if d.get('input_mode') == 'image_to_3d' and _num(iv_raw) is not None: details.append('Input adherence remains null: only uncalibrated DINO cosine similarity is available, which is not a 0–100 score')
 elif scope=='video':
  if _num(iv) is not None: iv=round(100*iv,4)
  sm=s.get('metrics') or {}
  sv=None  # Current value is scene DINO, not a judged/calibrated game-style score.
  if sm.get('scene_dino_similarity') is not None:
   scene=sm['scene_dino_similarity']; cosine=scene.get('mean_cosine') if isinstance(scene,dict) else scene
   if cosine is not None: details.append(f"Scene-reference mean DINO cosine={cosine:.4f} (diagnostic, uncalibrated)")
  ch=sm.get('character_dino') or {}
  if ch.get('score') is not None: details.append(f"Character-reference DINO cosine={ch['score']}, coverage={ch.get('crop_coverage')}")
 elif scope=='audio':
  sv=None; qv=None  # No evaluated game-style judge or perceptual audio quality score in this run.
  im=i.get('metrics') or {}
  if im.get('clap_cosine') is not None:
   details.append(f"CLAP text-audio cosine={im['clap_cosine']:.4f} (diagnostic, uncalibrated)")
   iv=None
  sig=(q.get('metrics') or {}).get('signal') or {}
  if sig.get('integrated_lufs') is not None: details.append(f"LUFS={sig['integrated_lufs']}; clipping={sig.get('clipping_sample_fraction')}; silence={sig.get('silence_sample_fraction')}")
 why=[]
 for label,val in [('Input adherence',iv),('Game style/input consistency',sv),('Traditional quality',qv)]:
  if val is None: why.append(label+'=null (no verifiable score in the source result or required evidence missing)')
 if d.get('failure_label'): why.append('failure_label='+str(d['failure_label']))
 notes=details+why+[str(n) for n in d.get('notes',[]) if d.get('notes')]
 scale=('0–100 (input/style/quality)' if scope in ('obj','scene') else 'Input/quality: 0–100; style: raw uncalibrated DINO cosine' if scope=='video' else 'Input: raw uncalibrated CLAP cosine; style/quality: 0–100' if scope=='audio' else '')
 return {'game':d.get('game'),'task_id':d.get('task_id'),'provider':d.get('provider'),'scope':scope,'input_mode':d.get('input_mode'),'delivered':d.get('delivered'),'input_adherence_score':iv,'game_style_input_consistency_score':sv,'traditional_quality_score':qv,'score_scale_note':scale,'notes':' | '.join(notes),'failure_label':d.get('failure_label'),'score_json':str(path)}

def build(run_dirs,out):
 paths=sorted({p for rd in map(Path,run_dirs) for p in (rd/'assets').rglob('score.json')})
 if not paths: raise ValueError('No score.json found')
 rows=[project_score(p) for p in paths];out=Path(out);out.mkdir(parents=True,exist_ok=True);fields=list(rows[0])
 with (out/'three_column_scores.csv').open('w',newline='') as f: w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows([{k:('null' if v is None else v) for k,v in r.items()} for r in rows])
 labels=[('input_adherence_score','Input adherence'),('game_style_input_consistency_score','Game style/input consistency'),('traditional_quality_score','Traditional quality')]
 fmt=lambda x:'null' if x is None else f'{x:.4f}' if isinstance(x,float) else str(x)
 lines=['# G001 three-column asset score summary','','Each asset has only three score columns. Raw algorithm outputs are notes, not additional score columns. null means no verifiable score in the source; do not fill scores or treat null as zero.','','|Asset|Provider|Type|Input adherence|Game style/input consistency|Traditional quality|Notes|','|---|---|---|---:|---:|---:|---|']
 for r in rows: lines.append('| '+' | '.join([str(r['task_id']),str(r['provider']),str(r['scope'])]+[fmt(r[x]) for x,_ in labels]+[r['notes'].replace('|','/')])+' |')
 lines+=['','## Scoring policy and coverage','', '- 3D: rubric pass rates and 0–4 style ratings map to 0–100; DINO cosine and palette Delta-E remain supporting notes, not extra score columns.','- CG: input rubric pass rates map to 0–100; the source style value is uncalibrated scene-reference DINO cosine and cannot be interpreted as a 0–100 style score.','- Audio: CLAP is text-audio cosine, not a 0–100 score. Validated style judgments and perceptual quality indices are not currently available. Signal values are notes only.','- Coverage: ']
 for f,l in labels:
  n=sum(r[f] is not None for r in rows);lines.append(f'- {l}: {n}/{len(rows)} known, {len(rows)-n} null.')
 lines+=['','## Source runs','']+[f'- `{rd}`' for rd in run_dirs];(out/'three_column_scores.md').write_text('\n'.join(lines)+'\n');return len(rows)
def main():
 p=argparse.ArgumentParser();p.add_argument('--run',type=Path,nargs='+',required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();print(build(a.run,a.out))
if __name__=='__main__':main()
