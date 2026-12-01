# Evaluation failure recovery handbook

Consult this handbook when evaluation fails. Find the matching symptom and resume from the last valid stage.

---

## 1. Inspect pipeline state first

**Before taking over or repairing a failure, perform these checks:**

1. Read the error field in `status.json`.
2. Read `takes/<k>/record/record_error.json`.
3. Read engine logs:
   - UE: `takes/<k>/record/native/take/unreal.log`, `runtime/ue_admission*/build.json`
   - Unity: `takes/<k>/record/import.log`, `import_result.json`
4. Find the **last valid stage**: reuse a complete valid publication; resume evidence/judge from a valid record, recording from a valid plan, or planning from a valid author entry.
5. Classify the failure using section 2.

---

## 2. Failure classification

| Symptom | Category | Recovery |
|---|---|---|
| `HARNESS_ERROR` | Harness failure | Section 3 |
| `Non-frozen trigger mode` | Invalid judgment output | F01 |
| `Basic BUG needs real observed counterexample` | Insufficient judgment evidence | F02 |
| `measured judge request exceeds versioned transport limits` | Request size exceeded | F03 |
| `JSONDecodeError: Unterminated string` | Incorrect JSONL splitting | F04 |
| capture slot busy / GUI slot busy | Engine lock conflict | Wait; do not run concurrently |
| UE compiler errors / missing plugins or modules | Project admission failure | Section 4 |
| Unity `error CS*` / missing packages / unreadable scene | Project admission failure | Section 4 |
| Gameplay crash / death / low score | Product behavior | Preserve the behavior and score it |
| `OUTPUT_TRUNCATED` | Transport truncation | F05 |
| TIMEOUT / 502 / 503 | Service failure | F06 |
| Image SHA matches but pixels differ | Images were resized | F07 |
| package-lock path changes (Three.js/npm) | Local plugin path drift | F08 |
| Schema rejects `EXACT_RUNTIME_INTAKE_COMPLETE` | Invalid receipt enum | F09 |
| `Incomplete response returned, reason: unknown` | Incomplete response | F10 |
| `Recorded plan native import bytes differ` | Post-recording derived provenance mismatch | F11 |
| `Author gameplay changed outside exact device-read translation` | Inconsistent SHA semantics | F12 |
| `Unreviewed isolated migration changes` | Isolated migration review failed | F13 |
| `Preserved EVENT wire receipt conflicts with current source` | Concurrent EVENT verification conflict | F14 |
| `max_output_tokens` truncation / incorrect schema shape | Truncated or malformed output | F15 |
| `Cannot uniquely bind input handler setting` | Missing input backend field | F16 |
| Cleanup fails with `Operation not permitted` | Cleanup permission failure | F17 |
| `NORMAL lacks genuine functional/processing proof` | Insufficient NORMAL evidence | F18 |
| Missing `scope/final` path | Path resolution failure | F19 |
| `Vite three/addons ENOENT` | Vite alias blocker | F20 |
| Cache scan `ReferenceScanDeferred` | Oversized metadata blocks scanning | F21 |
| Large reports consume disk space | Oversized diagnostic report | F22 |

---

## 3. Harness failures: write a recovery module

### 3.1 Diagnosis

- Identify the root cause from the earliest failure; do not guess.
- Check permitted repair scope in `pipeline/eval/repair/README.md`.
- Make minimal changes, addressing one failure at a time.

### 3.2 Implementation

Create `pipeline/eval/repair/<engine>_<scenario>_recovery.py`:

```python
from pathlib import Path

DESCRIPTION = "One-line description and applicability conditions"
ENGINES = ["ue5"]          # ["unity3d"] / ["godot"] / ["three_js"] / ["*"]
ERROR_PATTERNS = ["Matching error fragment"]

def apply(out: Path, **kwargs) -> dict:
    """Return {"ok": bool, "action": str, "detail": str}"""
    ...
```

Add the module to `REGISTRY` in `__init__.py`, then verify:

```python
from pipeline.eval.repair import describe
print(describe())
```

### 3.3 Unrepairable cases

Stop recovery implementation and record a blocker when:
- Required author delivery files are genuinely missing.
- Repair requires gameplay, balancing, AI, level, or asset changes.
- Required network access or external services are unavailable.
- Repair would change scoring semantics.

---

## 4. Project admission and compilation

**Work only in the evaluation copy `runtime/project`; keep the original delivery read-only.**

### Permitted

- Project/environment configuration: `.uproject`, `*.Build.cs`, `Config/*.ini`, Unity `ProjectSettings/`, `Packages/manifest.json`, `*.asmdef`
- Behavior-preserving compiler compatibility: missing includes/imports, equivalent API renames, casts, const, and override.
- Engine template files added solely for these compatibility repairs.

### Prohibited

- Changing gameplay, balancing, win/loss conditions, AI, levels, or UI text.
- Changing scenes, levels, prefabs, or authored resources.
- Deleting/commenting author code or replacing it with empty implementations.
- Changing evaluation tools, adapters, or recording plugins.
- Downloading resources or installing third-party packages.
- Altering Library/, Intermediate/, or anything outside the working directory.

### Procedure

1. Read failure logs and locate the **earliest** real error.
2. Confirm a permitted category and apply the smallest change.
3. Do not run the engine during this repair step.
4. If unrepairable, return `not_repairable` without changes.

---

## 5. Failure-specific recovery

### F01 Invalid judgments (trigger / BUG / NORMAL)

**Recognition**:
- `Non-frozen trigger mode`: trigger_mode is not inside the frozen enum
- `Basic BUG needs real observed counterexample`: the BUG has no real runtime counterexample
- `NORMAL lacks genuine functional/processing proof`: NORMAL cites only SRC/ACTION

**Principles**:
- A legal schema string does not equal a legal contract item by item
- BUG requires a genuinely observed counterexample (wrong behavior, crash); source suspicion or missing coverage is not enough
- NORMAL requires a citation with a real runtime effect; ACTION proves input, not effect
- UNVERIFIED must still obey the frozen enum

**Recovery**: one explicit piece of feedback (reminding of the correct rule), then the model re-judges independently. If a single correction fails again, stop and keep the original failure material. Do not hand-fill the mode, do not relax the enum, and do not treat missing coverage as a product bug.

---

### F02 Source/frame request exceeds limits

**Recognition**: `measured judge request exceeds versioned transport limits`

**Recovery order**:

1. First measure the real full request size against the frozen limit; do not substitute a local estimate
2. Split the complete source into ordered segments and save the original body/wire, segment order/boundaries/SHA
3. Every independent scoring task must obtain all source/necessary context and all pre-declared frames
4. Keep the same session with no compaction
5. A pre-preparation-stage failure is a local prerequisite problem, not a conclusion about model capacity

**Prohibited**: Trimming source, shrinking frames, raising the frozen limit, or retrying the same payload indefinitely.

---

### F03 JSONL Unicode split incorrectly by splitlines

**Recognition**: intake returns correct chunks/SHA and exit 0, yet local `verify_session` reports `JSONDecodeError: Unterminated string`

**Cause**: `str.splitlines()` also splits on U+0085/U+2028/U+2029, which can be legitimate literal keys rather than model truncation.

**Recovery**: Split lines only on `\n` (LF); do not resend successful segments, and do not delete call directories.

---

### F04 OUTPUT_TRUNCATED / truncated output

**Recognition**: The response is truncated mid-way, schema parsing fails, or the accepted partition is incomplete.

**Recovery**:

- Save the original output; do not write an ending for it
- Reuse the already accepted partitions and fill in only the missing parts
- When merging, re-check all original judgment items, citations, conflicts, and full context

**Prohibited**: Hand-writing an ending, discarding accepted partitions, or retrying the same payload indefinitely.

---

### F05 TIMEOUT / 502 / 503 / no complete response

**Recognition**: final keeps only thread/turn started, invocation is TIMEOUT with no response.

**Recovery**:

1. First check the real request state, late output, events/budget; do not confirm the root cause from the timeout alone
2. Keep every successful intake; the last qualifying stage is the current boundary
3. If a new route is needed, first make a real substantive fix, bind it precisely to the parent failure, and continue only after regression
4. When an external service is unavailable, save a recoverable state and continue with offline work

**Prohibited**: Resending the timed-out request unchanged; inferring a capacity root cause from a timeout.

---

### F06 Image actually resized (file SHA correct but pixels changed)

**Recognition**: File SHA, CLI arguments, and actual_delivery all match, yet the retained `input_image` has different dimensions/RGB.

**Cause**: The CLI's default image preprocessing resizes images, which a file-level audit alone cannot detect.

**Recovery**: Decode the retained data URL and compare dimensions/RGB image by image. Do not claim complete delivery based on file equality, exit 0, or a registry entry.

---

### F07 package-lock local plugin path changes with the evaluation copy (Three.js/npm)

**Recognition**: The author's `package.json` is byte-identical and the `file:` reference points at the same A3GamePlayable plugin, but the lock's link path key/resolved value changed.

**Recovery**: Prove the paths are equivalent; do not run npm update, do not change package/alias, and do not swap the plugin. If an attempted capture already exists, keep it and refuse to re-record; resume judging from the original record.

---

### F08 Unity M: receipt enum failure (`EXACT_RUNTIME_INTAKE_COMPLETE` rejected)

**Recognition**: The final runtime segment has already been completed by the app-server, but it returns `EXACT_RUNTIME_INTAKE_COMPLETE` while the original schema only accepts `EXACT_RUNTIME_CHUNK_RETAINED`.

**Applicability**: Only when the final runtime chunk's single-field string receipt enum fails; the actual turn is complete, and the complete original chunk order, inherited source/original-pixel session, absence of compaction/tool behavior, and remaining context capacity all pass formal validation.

**Recovery**:

- Append one receipt-only corrective call in the same thread; keep the schema unchanged, and do not resend/summarize/compress the original artifacts
- Keep the SHAs of the failed snapshot, request/response/schema/RPC
- Create a non-overwritable `receipt_correction.json`, allowing at most one new call
- Stop when recovery attempts are exhausted, the binding drifts, the thread differs, or the response is missing or invalid; do not retry the same payload indefinitely

**Note**: This approach also applies to any single runtime chunk (not limited to the last one); the whole group allows at most one correction.

---

### F09 `Incomplete response returned, reason: unknown`

**Recognition**: The RPC turn/completed returns failed, error.message is exactly `Incomplete response returned, reason: unknown`, and there is no complete response.

**Principles**: `unknown` must not be relabeled as max_output truncation.

**Applicability**: The corresponding thread/turn, original request/schema/events are already saved, and the session is retained with no post-recording recovery accepted for that task.

**Recovery**:

- A single same-session, exact-equivalent shared-schema call, expanded to restore all original constraints
- Keep the original failure; the original validator, complete source/original pixels, and frozen limits stay unchanged
- Do not claim recovery verification or general batch-expansion admission

---

### F10 `Recorded plan native import bytes differ` (post-recording derived provenance mismatch)

**Recognition**: The Editor adds recent-scene preferences to `UserSettings/EditorUserSettings.asset`; the receipt can exactly reverse-restore all original bytes, and the isolated snapshot policy explicitly omits that path, but the post-recording plan binding requires the native recorded SHA.

**Recovery**:

- Applies only when the exact receipt, original/recorded/derived SHAs, snapshot policy, and complete provenance migration all match for the path
- Materials, URP assets, and other content must still match the recorded session; do not extrapolate a general exemption
- Do not re-record, and do not fill in a zero score for the tool
- When the failure has already been partially materialized: keep all old failures/claims/counts and the partial state, and build an immutable successor from the latest parent failure

---

### F11 `Author gameplay changed outside exact device-read translation` (inconsistent SHA semantics)

**Recognition**: The isolated native input migration reports this error; the original source's full SHA binding is unchanged, the after bytes match, and the exact device-read translated text is equal, yet change.before_sha256 differs from the original file's raw SHA.

**Cause**: The migrator reads CRLF source with `Path.read_text()` and hashes the text digest after universal-newline conversion to LF, while input_adapter.verify compares against sha(before) of the raw bytes.

**Recovery**:

- Check both the raw and read_text UTF-8 digests, the CRLF count, and the complete original source binding
- Do not treat it as the author changing gameplay just because of the error text
- Do not hand-edit existing receipts or re-run the migration to bypass the guard
- While protecting the original raw source binding, clearly distinguish byte hashing from text hashing semantics

---

### F12 `Unreviewed isolated migration changes` (isolated migration review failed)

**Recognition**: evidence reports this error before the model call, usually involving `UserSettings/EditorUserSettings.asset`.

**Cause**: The Editor adds recent-scene preferences during recording; the original/recorded files differ only by the three inserted RecentlyUsedSceneGuid-0 lines under m_ConfigSettings; the isolated snapshot legitimately omits UserSettings.

**Recovery**:

- Strictly reverse-restore all original bytes, limited to the same tag/schema, the first recent-scene key, and the hex value/flags0
- Reject additional settings, multiple keys, different paths/originals/Editor, and any cleanup
- Do not re-record, and do not fill in a zero score for the product

---

### F13 Concurrent EVENT receipt verification conflict

**Recognition**: When a new Unity two-column stage re-checks already published results in admission history, `event_wire.persist` raises `Preserved EVENT wire receipt conflicts with current source`.

**Candidate cause**: Historical evidence uses a shared publication lock, and packet rebuilding still calls persist to unconditionally write_bytes to the same existing file; two verifiers running in parallel may race on truncation/read.

**Recovery**:

- First rebuild the complete wire read-only from each equivalence's source, original physical lines, and encoding, and verify the original source SHA and both complete receipt bytes
- After confirming the in-flight shared historical verifier state, formally continue evidence **serially** from the original identity's qualifying recording
- Do not delete locks or historical receipts, and do not run native again
- If a real difference reproduces stably: save the difference and fix the formal chain, the exact old code and producer binding, the targeted concurrency regression, and the real Unity E2E

---

### F14 Unity M: truncated output or wrong schema shape

**Recognition**: The complete Gameness judge response is actually `{"checks":[...]}` rather than a dict, or `max_output_tokens` explicitly truncated it.

**Recovery**:

- After the original schema rejects it, allow a single same-session complete-schema correction for this exact completed response only
- The original complete evidence/source/original pixels must still be retained, with parent failure/production SHA binding, no compaction, and sufficient remaining capacity
- Do not fill fields locally or infer scores
- Compute/persist/publish only after the real complete judge response appears

---

### F15 Unity M: receipt context wrapper and equivalent transport for consecutive-integer schemas

**Recognition**: Receipt recovery is blocked by an over-strict string equality because the actual session includes AGENTS/environment and image open/close wrappers; or a consecutive-integer enum repeatedly expanded in the schema causes an over-limit request.

**Recovery**:

- Receipt recovery: recognize only the explicit envelope, require the complete original prompt and image order to match exactly, keep the original snapshot byte prefix, stay in the same thread for two rounds, and have no compaction
- Integer enum compression: replace with an equivalent minimum/maximum only when all members are genuine integers and the set is **fully consecutive**; keep enums with gaps unchanged
- Preserve the original enum SHA, position, count, and bounds at each occurrence
- Do not resend already accepted originals or runtime chunks, and do not raise window/frame/event limits

---

### F16 Unity ProjectSettings missing the input backend field

**Recognition**: `Cannot uniquely bind input handler setting`; the original PlayerSettings field is missing while the saved isolated copy matches the per-file SHA exactly. A missing field is not proof that the original value was the erroneous 0.

**Recovery**:

- Insert the indented `activeInputHandler: 1` only inside the unique PlayerSettings mapping; keep the original read-only
- Preserve the bytes of other fields and reject duplicate or malformed fields
- Batch-expansion admission is allowed only after genuine native success
- Passing a unit test must not be treated as a new capability

---

### F17 Post-recording cleanup failure (`Operation not permitted`)

**Recognition**: The Editor already exited with 0 and the original input/view teardown passed, but the group/detached verification records EPERM, so the original capture is non-qualifying and is persistently stopped.

**Recovery**:

- Keep the original cleanup/verification unchanged, with `capture_accepted=false` and `scoring_authorized=false`
- Do not certify an after-the-fact exit as the original recording passing
- Do not claim the EPERM root cause is proven or that the adapter has been fixed
- A new native run must still match the complete production admission
- The old recording must not be used for scoring

---

### F18 `NORMAL lacks genuine functional/processing proof`

See F01 (insufficient NORMAL evidence).

---

### F19 Missing scope/final path

**Recognition**: The scope/final/config path cannot be found, or nested/descendant/owner identities are confused.

**Recovery**:

- Locate the evidence root from the existing publication.score_file plus the exact identity/ancestors/provenance
- The frozen scope/revision and the publication may belong to a parent owner
- A top-level auth with intake only does not prove a valid descendant has no final
- Do not copy scope, move the run, fabricate invocation/auth, or re-record

---

### F20 Vite three/addons ENOENT

**Recognition**: `ENOENT .../node_modules/three/addons/controls/PointerLockControls.js`, while `examples/jsm/...` really exists.

**Cause**: The author's alias `three: path.resolve(here, 'node_modules/three')` performs prefix replacement that bypasses exports; this differs from the package not being installed.

**Recovery**:

- The last qualifying stage is the frozen plan, with no qualifying record
- It can be recovered only if the fixed remote genuinely has a download omission that matches the original delivery
- Otherwise, keep the author's configuration blocker: do not change the alias, add an addons symlink, or swap the plugin to impersonate the original
- Keep the blocker fact and continue with other projects that can progress

---

### F21 Cache scan `ReferenceScanDeferred`

**Recognition**: `receipt.status=COMPLETE`, all candidates `PRESERVED`, actual deletions 0, `reference_scan.scan_complete=false`, and the error is `ReferenceScanDeferred('Metadata exceeds bounded scan size; no deletion authorized')`.

**Cause**: The current `native_scored_cache.reference_scan` stops scanning historical metadata larger than `MAX_REFERENCE_FILE_BYTES`; even with `hits=[]` that does not prove references were fully checked.

**Recovery**:

- Keep the oversized original logs, the original cache, the failure, and all old/new scan receipts
- Do not delete logs or old scans, do not exclude reference roots, and do not raise the frozen limit
- Do not treat COMPLETE as already deleted, and do not manually rmtree to bypass eligibility
- Record it as a blocker and continue with other work that does not depend on reclaiming that cache

---

### F22 Large diagnostic reports consume disk

**Recognition**: Multi-GiB historical `reference_scan.json` / `reference_classifications.json` files are referenced by the evidence chain and cannot be deleted as unreferenced cache.

**Handling (lossless filesystem compression, quiescent files only)**:

Applicability: generated diagnostic files that are quiescent, have no open handles, have a single hard link, and have no existing special resource fork. This does not modify author originals, judge transport, or scoring.

1. Verify the owning publication lock and the writer
2. Save the complete SHA/size/mtime/xattrs and allocated block count
3. Estimate temporary space and leave 8 GiB
4. Compress only into a new temporary file in the same directory, using system LZFSE in 64 KiB blocks
5. Keep the compressed resource below the 2 GiB format boundary in this round; if it would exceed that, keep the original file
6. First read back fully to verify SHA, user xattrs, and size, then re-verify the original file identity/SHA and that no handles are open
7. Atomically replace the same path while holding the lock; after replacement, read back fully to verify SHA and actual allocated blocks
8. On failure, delete only your own temporary copy

**Note**: F22 only reduces disk allocation; it does not resolve the F21 scanning problem.

---

## 6. Unity M-specific failures

### Unity M: admission failure caused by production binding drift

**Recognition**: Unity M two-column formal admission is addressed by the normalized JSON SHA of the complete production bindings; at takeover, no admission exists for the current SHA, but the workspace contains an earlier qualifying admission and/or already published columns.

**Cause**: The old `unity-m-complete-two-column-admission.v1` `verify_transition` only accepts `GATE_ONLY_NO_SCORING_OR_TRANSPORT_CHANGE` differences across five specified gate files; newly added modules (input adapter, evidence/judge/runtime, materialization/runtime-reuse) cannot be disguised as gate-only.

**Recovery**:

1. Compute all production SHAs and the difference set read-only
2. Archive the exact old bytes of the formal verifier to be changed
3. Keep each old producer/publication's historical binding
4. Establish a minimal requalification scope that permits the identity/column/operation
5. Run the formal targeted regression
6. Then run the real Unity E2E using the unfinished qualifying target column
7. Only after full completion may a current-SHA admission be generated

**Prohibited**: Clearing claims, repeating native, or re-judging already valid columns; treating a passing test as a completed E2E.

---

### Unity M: custom assembly csproj IDE transformation

**Recognition**: After F11 (Build snapshot exclusion) has proven the Build omission, the actual evidence continues to fail at `changed_authored`; the five custom assembly csproj files differ only by input define switches and known input shim reference index changes, and `.vscode` differs only by the default solution selection.

**Recovery**:

- For any root csproj, exactly reverse-restore the input defines and known reference deltas; all other XML must be byte-identical
- For `.vscode`, only a single literal field replacement is allowed, and the before/after solutions must really exist
- Still only that existing recorded evidence/judge; do not expand to native/batch before a real two-column publication+sync passes

---

### Unity M: shared native lease race after long qualification verification

**Recognition**: After qualification verification takes a long time, an external session acquires the shared queue EX lease; one LOCK_NB attempt during capture raises `BlockingIOError`.

**Recovery**:

- Confirm ownership with lsof/the real ancestor process; the stale PID inside the lock file is not proof
- Wait boundedly for the real flock with a single workspace native worker (1200 seconds, checking every 5 seconds)
- After acquiring the shared lease, still perform the original safety/source/pin/Editor/disk/record/cleanup qualification
- Do not bypass an external lock and do not terminate other sessions
- Keep the external lock and do not work around it

---

## 7. General principles

- **Last qualifying stage first**: if an accepted result exists, resume from it; do not re-record an already qualifying recording
- **Preserve raw material**: do not delete failures/claims/counts/original output; a substantive fix must bind to the parent failure
- **Tool failure is not product failure**: `HARNESS_ERROR` does not count as a product zero and is not filled in as a placeholder 0
- **No retry without change**: resending the same input indefinitely only wastes budget; retry only after a substantive fix
- **About a 10-minute troubleshooting slice**: this is not permanent abandonment of eligibility; come back and continue once the root cause is clear
- **Disk**: run `df -h /` before every engine launch; stop and report below 20 GiB, and always keep 8 GiB free
- **Parallel resources**: `A3GAME_EXCLUSIVE_ENGINE=1 A3GAME_GUI_SLOTS=1`; never let two sessions occupy one recording slot at the same time

---

## 9. UE5-specific failures

### UE01 shutdown times out after recording completes

**Recognition**: During the UE take recording the complete observation window and all inputs have finished, but the engine shutdown times out on media component teardown, and `record_error.json` shows shutdown-related errors.

**Cause**: UE's media/audio component teardown during shutdown exceeds the budget; this is not a failure of the recording itself.

**Recovery**:

- Verify the take really completed: all planned inputs were delivered (with receipts), the complete observation window elapsed, and the exit request came after all observations
- If all of the above hold, qualify this take with `ue_completed_shutdown_recovery.py`
- Keep all original record material untouched; do not re-record and do not change scoring

**Prohibited**: This approach must not be used when the recording is incomplete (game crash, startup failure); do not delete shutdown failure evidence.

**Module**: `pipeline/eval/repair/ue_completed_shutdown_recovery.py`

---

### UE02 UE compilation/configuration compatibility problems

**Recognition**: UE native admission fails, `build.json` shows C++ compile errors, or `unreal.log` contains `error`-level compile failures. Common cases: an engine upgrade renames APIs, a `#include` is missing, or `const`/`override` modifiers do not match.

**Cause**: Code the author wrote against an older engine version fails to compile on the new one; this is not a gameplay logic problem.

**Recovery**:

1. Read `build.json`, find the first `error` line, and confirm it is a compile-compatibility problem (not a missing asset or missing module)
2. Make the minimal change in the evaluation copy: add the missing `#include`, use the equivalent new API for a rename, apply casts, add `const`/`override`
3. Point the `A3GAME_UE_COMPILE_COMPAT_PLAN` environment variable at the SHA-bound repair plan and use `ue_compile_compat.py`

**Prohibited**: Changing any gameplay logic, changing `.uasset`/`.umap`, deleting author code, or changing scoring.

**Module**: `pipeline/eval/repair/ue_compile_compat.py`

---

### UE03 UE recording plugin missing (missing recorder)

**Recognition**: UE admission fails with `recorder not found`, `A3GamePlayable plugin not loaded`, or a similar missing-plugin error.

**Cause**: The author's `.uproject` does not declare the `A3GamePlayable` plugin dependency, or the plugin path is wrong.

**Recovery**:

1. Check the `.uproject` `Plugins` array and confirm the `A3GamePlayable` entry is missing
2. Add the plugin declaration in the evaluation copy's `.uproject`
3. Use the admission recovery script, binding the original plan and existing admission material, without re-planning

**Prohibited**: Do not change any game code under `Source/`; do not delete existing admission material; do not change scoring.

**Module**: `pipeline/eval/repair/ue_g020_admission_recovery.py`

---

### UE04 UE launch_source path is wrong

**Recognition**: The `.uproject` path that `launch_source` in the plan points at does not exist, reporting `launch_source <path> does not exist in the project`.

**Cause**: The project directory structure the author delivered does not match the entry path the plan expected (for example, the `.uproject` is in a subdirectory rather than the root).

**Recovery**:

1. Confirm the actual `.uproject` location in the delivery
2. Use `ue_g025_launch_path_recovery.py` to change only the plan's `launch_source` field to the correct path
3. Bind the SHA of the original plan that failed; do not call the planner again

**Prohibited**: Do not move project files; do not change game code; do not add planner calls.

**Module**: `pipeline/eval/repair/ue_g025_launch_path_recovery.py`

---

### UE05 UE take1 tool failure, then run take2

**Recognition**: take1 fails because of a harness failure (not a game crash), a complete plan exists, and one more take2 run is needed.

**Cause**: The take1 failure comes from the admission or capture toolchain, not from the game itself, so the original plan is still valid.

**Recovery**:

1. Confirm the take1 failure cause is a toolchain problem (not a game crash or a completely unresponsive UI)
2. Keep all take1 material (plan, failure record, admission material)
3. Use `ue_g025_take2_recovery.py` to run take2 once, without calling the planner again

**Prohibited**: Do not delete take1 material; do not change scoring; do not retry after take2 fails.

**Module**: `pipeline/eval/repair/ue_g025_take2_recovery.py`

---

### UE06 UE missing Editor target file

**Recognition**: UE admission fails, reporting `Editor target not found` or `{ProjectName}Editor.Target.cs missing`.

**Cause**: The author did not provide an Editor target file, so UE compilation cannot find the Editor entry point.

**Recovery**:

1. Confirm that `{ProjectName}Editor.Target.cs` is missing under `Source/`
2. Add a standard Editor target file in the evaluation copy (engine template content, containing no game logic)
3. Use `ue_g035_target_recovery.py`, binding the original plan and existing admission material

**Prohibited**: Do not change any game code; do not change `.umap`/`.uasset`; do not change scoring.

**Module**: `pipeline/eval/repair/ue_g035_target_recovery.py`

---

## 8. Process for a newly discovered failure

1. Confirm the failure is not handled by an existing `pipeline/eval/repair/` script
2. Save the root cause, the last valid stage, and the exact failure evidence
3. Write `<engine>_<scenario>_recovery.py` and register it in REGISTRY
4. Switch to another project that can progress, then retry with the new script when you come back
5. Append a section at the bottom of this file (same format as above), noting the engine, stage, and verification status

### Unity: UPM exit message masks compile errors (2026-11-27, log-verified)

- **Recognition**: The import log shows error CS0246 / CS0234 followed by [Package Manager] Server::Kill -- Server was shutdown.
- **Cause**: The classifier treated the UPM shutdown message as manifest corruption; that message also cannot prove OOM. The actual G045 errors this time involved NUnit and LightLane namespace references in OracleTests.cs.
- **Recovery**: Remove the Server::Kill package-error match and the unfounded OOM inference, keep JSON/manifest and compile-error classification, and inspect the actual import.log.
- **Prohibited**: Claiming package corruption or resource exhaustion from the shutdown message alone; deleting tests or changing gameplay to work around compilation; repeatedly deleting Library.
- **Verification status**: The shutdown-message, compile-error-with-shutdown-message, JSON-error, and existing G045 log assertions pass; full evaluation has not yet been restored.
