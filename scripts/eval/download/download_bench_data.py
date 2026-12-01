#!/usr/bin/env python3
"""Download runnable examples, assets, or frozen refinement source games.

Use --dry-run to read the remote manifest and print the plan without downloading
archives or writing local files. Stage 3 also downloads assets listed by the shipped refinement import tasks.
Requirements and tasks ship in eval_data/init_game and eval_data/refinement/task.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile
import tempfile
from urllib.request import Request, urlopen

REPO_ROOT = Path(__file__).resolve().parents[3]
HF_REPO = 'YY222/bench'
REMOTE_ROOT = 'outputs/initial_game_gen/gpt_sol6p1/refine_original13_20261104'
DEFAULT_OUTPUT = REPO_ROOT / 'test_data/eval_data/refinement/games'
DEFAULT_ASSETS = REPO_ROOT / 'test_data/eval_data/asset'
DEFAULT_TASKS = REPO_ROOT / 'test_data/eval_data/refinement/task'
EXAMPLES_ROOT = 'examples/stage1'
DEFAULT_EXAMPLES = REPO_ROOT / 'test_data/example'
ASSET_SCOPES = {'obj': '3d_object', 'scene': '3d_scene', 'cg': 'cg_video',
                'audio': 'audio', 'motion': 'motion'}


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def relative_path(value):
    if not isinstance(value, str) or not value or '\\' in value:
        raise ValueError(f'Invalid relative path: {value!r}')
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in ('', '.', '..') for part in value.split('/')):
        raise ValueError(f'Invalid relative path: {value!r}')
    return path


def validate_game(game):
    if not re.fullmatch(r'G\d{3}_[A-Za-z0-9_.-]+', game['game_id']):
        raise ValueError('Invalid game ID')
    relative_path(game['project_root'])
    archive = relative_path(game['archive'])
    if len(archive.parts) != 1 or not game['archive'].endswith('.tar.gz'):
        raise ValueError('Invalid archive name')
    if not re.fullmatch('[0-9a-f]{64}', game['archive_sha256']):
        raise ValueError('Invalid archive SHA256')
    files = game['files']
    if not files or len(files) != game['file_count']:
        raise ValueError('Manifest file count mismatch')
    for name, digest in files.items():
        relative_path(name)
        if not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError('Invalid file SHA256')
    return game


def select_games(manifest, selection=None, *, schema='bench.sol-original13-download.v1'):
    if manifest.get('schema') != schema:
        raise ValueError('Unsupported source manifest schema')
    games = [validate_game(game) for game in manifest['games']]
    if len({g['game_id'] for g in games}) != len(games):
        raise ValueError('Duplicate game IDs in source manifest')
    if not selection:
        return games
    requested = {item.strip() for item in selection.split(',') if item.strip()}
    selected = [g for g in games if g['game_id'] in requested or g['game_id'][:4] in requested]
    missing = requested - {g['game_id'] for g in selected} - {g['game_id'][:4] for g in selected}
    if missing:
        raise ValueError('Unknown games: ' + ', '.join(sorted(missing)))
    return selected


def verify_project(project, game):
    if Path(project).is_symlink() or Path(project).parent.is_symlink():
        raise ValueError('Project destination must not be a symbolic link')
    paths = list(Path(project).rglob('*'))
    if any(path.is_symlink() for path in paths):
        raise ValueError('Project contains symbolic links')
    actual = {p.relative_to(project).as_posix(): sha256(p) for p in paths if p.is_file()}
    if actual != game['files']:
        raise ValueError(f"Existing project differs from frozen source: {project}")


def extract_project(archive, game, output_root, *, destination=None):
    """Verify and rebase only the manifest's project files; publish atomically."""
    validate_game(game)
    if Path(archive).stat().st_size != game['archive_bytes'] or sha256(archive) != game['archive_sha256']:
        raise ValueError('Archive size or SHA256 mismatch')
    destination = Path(destination) if destination is not None else Path(output_root) / game['game_id'] / 'project'
    if destination.is_symlink() or destination.parent.is_symlink():
        raise ValueError('Project destination must not be a symbolic link')
    if destination.exists():
        verify_project(destination, game)
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    prefix = relative_path(game['project_root'])
    with tempfile.TemporaryDirectory(prefix='.extract-', dir=destination.parent) as temp:
        staging = Path(temp) / 'project'
        staging.mkdir()
        seen = set()
        total = 0
        with tarfile.open(archive, 'r:gz') as tar:
            for member in tar:
                name = member.name.rstrip('/')
                if name.startswith('./'):
                    name = name[2:]
                path = relative_path(name)
                if member.isdir():
                    if not (path == prefix or path in prefix.parents or prefix in path.parents):
                        raise ValueError('Archive directory outside project')
                    continue
                if not member.isfile() or prefix not in path.parents:
                    raise ValueError('Archive contains a link or a file outside project')
                rel = path.relative_to(prefix).as_posix()
                if rel not in game['files'] or rel in seen:
                    raise ValueError('Unexpected or duplicate archive member: ' + rel)
                seen.add(rel)
                total += member.size
                if total > game['unpacked_file_bytes']:
                    raise ValueError('Archive exceeds manifest unpacked size')
                target = staging / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(member) as source, target.open('xb') as dest:
                    shutil.copyfileobj(source, dest)
                target.chmod(member.mode & 0o777)
                if sha256(target) != game['files'][rel]:
                    raise ValueError('Extracted file SHA256 mismatch: ' + rel)
        if seen != set(game['files']) or total != game['unpacked_file_bytes']:
            raise ValueError('Archive is missing project files')
        if destination.exists():
            raise ValueError('Project appeared during extraction; refusing to overwrite')
        staging.rename(destination)
    return destination


def resolve_revision(repo, revision):
    with urlopen(Request(f'https://huggingface.co/api/datasets/{repo}/revision/{revision}'), timeout=60) as response:
        return json.load(response)['sha']


def remote_manifest(repo, revision, *, root=REMOTE_ROOT):
    """Pin a moving revision once, before reading metadata or downloading files."""
    commit = resolve_revision(repo, revision)
    url = f'https://huggingface.co/datasets/{repo}/resolve/{commit}/{root}/manifest.json'
    with urlopen(Request(url), timeout=60) as response:
        manifest = json.load(response)
    return commit, manifest


def asset_plan(repo, commit, prefix, games=None, scope=None):
    """Map remote <game>/assets payloads to the local Stage 2 input layout."""
    from huggingface_hub import HfApi
    from huggingface_hub.hf_api import RepoFile, RepoFolder
    api = HfApi()
    prefix = str(relative_path(prefix))
    directories = [entry.path for entry in api.list_repo_tree(repo, path_in_repo=prefix,
        revision=commit, repo_type='dataset') if isinstance(entry, RepoFolder)
        and re.fullmatch(r'G\d{3}_[A-Za-z0-9_.-]+', PurePosixPath(entry.path).name)]
    requested = {item.strip() for item in (games or '').split(',') if item.strip()}
    selected = [path for path in directories if not requested or
                PurePosixPath(path).name in requested or PurePosixPath(path).name[:4] in requested]
    matched = {PurePosixPath(path).name for path in selected}
    missing = requested - matched - {name[:4] for name in matched}
    if missing:
        raise ValueError('Unknown asset games: ' + ', '.join(sorted(missing)))
    rows = []
    for game in sorted(selected):
        subtree = game + '/assets' + ('/' + ASSET_SCOPES[scope] if scope else '')
        for entry in api.list_repo_tree(repo, path_in_repo=subtree, recursive=True,
                                        revision=commit, repo_type='dataset'):
            if not isinstance(entry, RepoFile) or PurePosixPath(entry.path).name == '.gitkeep':
                continue
            relative = relative_path(entry.path).relative_to(relative_path(prefix)).as_posix()
            lfs = entry.lfs
            digest = lfs.get('sha256') if isinstance(lfs, dict) else getattr(lfs, 'sha256', None)
            rows.append(dict(path=entry.path, relative=relative, size=entry.size,
                             sha256=digest, blob_id=entry.blob_id))
    if not rows:
        raise ValueError('No asset files matched the download selection')
    return rows


def verify_asset(path, row):
    if Path(path).is_symlink() or Path(path).stat().st_size != row['size']:
        raise ValueError('Asset size or file type mismatch: ' + str(path))
    if row['sha256']:
        valid = sha256(path) == row['sha256']
    else:
        digest = hashlib.sha1(f"blob {row['size']}\0".encode())
        with Path(path).open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        valid = digest.hexdigest() == row['blob_id']
    if not valid:
        raise ValueError('Asset hash mismatch; refusing to overwrite: ' + str(path))


def download_assets(args):
    commit = resolve_revision(args.repo, args.revision)
    rows = asset_plan(args.repo, commit, args.asset_prefix, args.games, args.scope)
    output = (args.output_root or DEFAULT_ASSETS).expanduser().resolve()
    print(f'Dataset: {args.repo}@{commit}')
    print(f'Asset output root: {output}')
    print(f"Selected: {len(rows)} files, {sum(row['size'] for row in rows):,} bytes")
    for row in rows:
        print(row['path'], '->', output / row['relative'])
    if args.dry_run:
        return 0
    download_asset_rows(args.repo, commit, rows, output, args.cache_dir)
    return 0


def download_asset_rows(repo, commit, rows, output, cache_dir=None):
    """Download a pinned plan; keep existing verified files and publish atomically."""
    from huggingface_hub import hf_hub_download
    for row in rows:
        destination = output / relative_path(row['relative'])
        if not destination.resolve().is_relative_to(output):
            raise ValueError('Asset destination escapes output root')
        if destination.exists():
            verify_asset(destination, row)
            continue
        source = hf_hub_download(repo_id=repo, repo_type='dataset', revision=commit,
                                 filename=row['path'], cache_dir=cache_dir)
        verify_asset(Path(source).resolve(), row)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
            temp = Path(stream.name)
            try:
                with Path(source).open('rb') as payload:
                    shutil.copyfileobj(payload, stream)
                stream.close()
                temp.replace(destination)
            finally:
                temp.unlink(missing_ok=True)


def refinement_asset_plan(repo, commit, prefix, games, tasks_root):
    """Select only task-required asset folders and reject missing remote payloads."""
    required = set()
    for game in games:
        game_id = game['game_id']
        task_file = Path(tasks_root) / game_id / 'import.json'
        tasks = json.loads(task_file.read_text(encoding='utf-8'))
        for task in tasks:
            kind, task_id = task['asset_kind'], task['task_id']
            if kind not in ASSET_SCOPES.values():
                raise ValueError(f'{game_id}: unsupported asset kind {kind}')
            if len(relative_path(task_id).parts) != 1:
                raise ValueError('Invalid asset task ID: ' + task_id)
            required.add(f'{game_id}/assets/{kind}/{task_id}')
    if not required:
        return []
    remote = asset_plan(repo, commit, prefix, ','.join(g['game_id'] for g in games))
    selected, matched = [], set()
    for row in remote:
        parts = relative_path(row['relative']).parts
        folder = '/'.join(parts[:4])
        if len(parts) > 4 and folder in required:
            selected.append(row)
            matched.add(folder)
    missing = required - matched
    if missing:
        raise ValueError('Refinement assets missing from remote task folders: ' + ', '.join(sorted(missing)))
    return selected


def download_examples(args):
    commit, manifest = remote_manifest(args.repo, args.revision, root=EXAMPLES_ROOT)
    games = select_games(manifest, args.games, schema='bench.stage1-examples.v1')
    if args.engine:
        games = [game for game in games if game['engine'] == args.engine]
    if not games:
        raise ValueError('No Stage 1 examples matched the selection')
    output = (args.output_root or DEFAULT_EXAMPLES).expanduser().resolve()
    print(f'Dataset: {args.repo}@{commit}')
    for game in games:
        if game['engine'] not in {'godot', 'three_js', 'unity3d', 'ue5'}:
            raise ValueError('Invalid example engine')
        destination = output / game['engine'] / game['game_id'] / 'example_v1'
        print(f"{game['game_id']}: {game['archive_bytes']} bytes -> {destination}")
        if args.dry_run:
            continue
        from huggingface_hub import hf_hub_download
        archive = hf_hub_download(repo_id=args.repo, repo_type='dataset', revision=commit,
                                  filename=f"{EXAMPLES_ROOT}/{game['archive']}", cache_dir=args.cache_dir)
        extract_project(archive, game, output, destination=destination)
        print('Verified:', destination)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--stage', choices=('1', '2', '3'), default='3', help='1=whitebox examples; 2=asset inputs; 3=frozen source games plus required assets')
    parser.add_argument('--engine', choices=('godot', 'three_js', 'unity3d', 'ue5'), help='Stage 1 example engine')
    parser.add_argument('--games', help='Comma-separated short or full game IDs; default: all available')
    parser.add_argument('--scope', choices=tuple(ASSET_SCOPES), help='Stage 2 asset type filter')
    parser.add_argument('--asset-prefix', default='outputs', help='Remote parent of game asset directories')
    parser.add_argument('--asset-output-root', type=Path, default=DEFAULT_ASSETS,
                        help='Stage 3 companion asset root; use the same --asset-root for generation if overridden')
    parser.add_argument('--tasks-root', type=Path, default=DEFAULT_TASKS,
                        help='Stage 3 task root containing <GameID>/import.json')
    parser.add_argument('--games-only', action='store_true',
                        help='Stage 3: explicitly skip downloading companion task assets')
    parser.add_argument('--repo', default=HF_REPO)
    parser.add_argument('--revision', default='main', help='Dataset commit, branch or tag')
    parser.add_argument('--output-root', type=Path,
                        help='Override the examples root (stage 1), asset root (stage 2), or games root (stage 3)')
    parser.add_argument('--cache-dir', type=Path, help='Optional Hugging Face download cache')
    parser.add_argument('--dry-run', action='store_true', help='Read metadata only; no archives or local writes')
    args = parser.parse_args(argv)
    if args.stage == '1':
        if args.scope or args.games_only:
            parser.error('--scope and --games-only do not apply to Stage 1')
        return download_examples(args)
    if args.engine:
        parser.error('--engine applies only to --stage 1')
    if args.stage == '2':
        return download_assets(args)
    if args.scope:
        parser.error('--scope applies only to --stage 2')
    commit, manifest = remote_manifest(args.repo, args.revision)
    games = select_games(manifest, args.games)
    output = (args.output_root or DEFAULT_OUTPUT).expanduser().resolve()
    print(f'Dataset: {args.repo}@{commit}')
    for game in games:
        print(f"{game['game_id']}: {game['archive_bytes']} bytes -> {output / game['game_id'] / 'project'}")
    print(f"Selected: {len(games)} games, {sum(g['archive_bytes'] for g in games):,} archive bytes")
    assets = [] if args.games_only else refinement_asset_plan(
        args.repo, commit, args.asset_prefix, games, args.tasks_root)
    asset_output = args.asset_output_root.expanduser().resolve()
    if not args.games_only:
        print(f'Required asset output root: {asset_output}')
        print(f"Selected companion assets: {len(assets)} files, {sum(r['size'] for r in assets):,} bytes")
        for row in assets:
            print(row['path'], '->', asset_output / row['relative'])
    if args.dry_run:
        return 0
    from huggingface_hub import hf_hub_download
    for game in games:
        destination = output / game['game_id'] / 'project'
        if destination.exists():
            verify_project(destination, game)
            print('Already verified:', destination)
            continue
        archive = hf_hub_download(repo_id=args.repo, repo_type='dataset', revision=commit,
                                  filename=f"{REMOTE_ROOT}/{game['archive']}", cache_dir=args.cache_dir)
        project = extract_project(archive, game, output)
        receipt = dict(schema='bench.refinement-source.v1', repo_id=args.repo, revision=commit,
                       archive=f"{REMOTE_ROOT}/{game['archive']}", archive_sha256=game['archive_sha256'],
                       original_project_root=game['project_root'], engine=game['engine'],
                       file_count=game['file_count'], inventory_digest=game['inventory_digest'])
        project.with_name('source.json').write_text(json.dumps(receipt, indent=2) + '\n')
        print('Verified:', project)
    download_asset_rows(args.repo, commit, assets, asset_output, args.cache_dir)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
