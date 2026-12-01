"""Mechanic Completeness: whitebox-mechanic10-50-100.v3 / outcome_frame_v1.

Per atom (one frozen tiered-core C2 subcheck), highest tier only:
  10  author source proves the mechanism exists (cited source line)
  50  observed working on the correct target, no known basic bug
  100 a real result frame clearly shows the intended outcome happened
Endpoint score = 100 * mean(atom credits); column = mean of endpoints.
Exact timing / distances / numbers are diagnostics only, never tier gates.
"""
from collections import defaultdict

from ..core.llm import B
from ._formats import tiered_credit, tiered_schema

KEY = 'mechanic'
NAME = 'Mechanic Completeness'
FORMAT = 'tiered'
CLEAR = 'clear_target_result'
BASIC_FLAGS = ('correct_target', 'functional_effect_proven', 'no_basic_bug')
RESULT_FLAGS = ('correct_target', 'genuine_gameplay_result', 'causal_context_sufficient', 'no_basic_bug')


def item_schema():
    return tiered_schema(basic_extra={},
                         result_extra={'genuine_gameplay_result': B, 'causal_context_sufficient': B},
                         clear_label=CLEAR)


def credit(row, verdict):
    return tiered_credit(verdict, basic_flags=BASIC_FLAGS, result_flags=RESULT_FLAGS, clear_label=CLEAR)


def aggregate(rows, credits):
    endpoints = defaultdict(list)
    for r in rows:
        endpoints[r['group']].append(credits[r['id']])
    return sum(100.0 * sum(v) / len(v) for v in endpoints.values()) / len(endpoints)


# --- frozen per-case standard (source-only, before any runtime judge) -------
STANDARD_FIELDS = ('visible_goal', 'result_frame_description', 'correct_target', 'necessary_context',
                   'representative_basic_function')

STANDARD_PROMPT = '''Freeze the source-only outcome_frame_v1 standard for every frozen mechanic CHECK of this case.
No runtime images, old verdicts or scores are supplied. Use the frozen mechanism intent and the original
author sources of ALL listed deliveries; never infer goals from a successful recording or implementation
convenience. The same functional goal applies to every model, even if one implementation is incomplete.
10% implementation exists. 50% representative basic function actually works correctly, goal not sufficiently
proven. 100% a real final mechanism-result frame clearly proves its intended visible goal occurred, with correct
target and genuine gameplay effect and no known basic-function bug. This is NOT full original specification compliance.
Exclude exact milliseconds/latency/simultaneity/durations/cooldowns; exact distance/radius/angle/coordinates/speed;
exact damage/multiplier/formula; exhaustive modes/branches/boundaries/parameter combinations. These are diagnostic
only at BOTH 50% and 100%; do not reintroduce them via goal, frame, context or bug definitions. Do not require two
observations, internal fields, per-projectile IDs, guard logs, a positive control, every rejection or full-game
success. A single clear frame can suffice; require additional real context only to resolve actual
target/effect/causality ambiguity. A refusal still needs proof the operation occurred and was handled.
Define visible_goal, result_frame_description, correct_target, necessary_context, representative_basic_function,
basic_function_bugs and permitted_trigger_modes for every CHECK id. Copy original_requirement_diagnostic_only
byte-for-byte from CHECKS.requirement for traceability only. Preserve semantic intent: if the goal is damage, do not
add a kill; if the goal is defeat, damage alone is 50. For compound specs define the principal functional outcome.
Wrong target, enemy healing on attack, fabricated reload resources are bugs; correct effect with numeric discrepancy
is not. Missing footage is unknown, not a product bug. Return only the exact schema.'''

JUDGE_RULES = '''Mechanic Completeness (tiered): award the highest supported tier per mechanic. 10%: valid implementation source. 50%: observed basic functionality is normal, targets the correct object, and has no basic bug, but the target outcome is not sufficiently proven. 100%: actual final frames for the mechanic clearly prove the frozen target outcome, correct target, real gameplay effect, necessary causal context, and no known basic bug. 100% does not mean PASS on the full original specification.
Exact timing, response windows, same-frame behavior, durations, cooldowns, distances, radii, angles, coordinates, speeds, damage, multipliers, formulas, and exhaustive modes/boundaries/alternative branches are diagnostic only and must not gate 50 or 100. Two timestamps, per-projectile IDs, guard logs, a particular state, full positive controls, all rejection branches, and game completion are not required.
Prefer actual FRAME evidence of the corresponding mechanic outcome. A later reset or global failure does not erase an outcome that occurred. One clear frame is sufficient. Source/ACTION/STATE/EVENT/logs establish identity, prerequisites, or causal context and cannot alone replace the outcome frame required for 100%; an ambiguous frame means NOT_PROVEN.
An actual required knockdown can earn 100; damage to the correct target without proven knockdown can earn 50. If damage alone is required, proven damage can earn 100. A swing animation is not damage, a decorative collapse is not a knockdown, and success text does not prove all mechanics. Basic bugs such as wrong targets, attacks healing enemies, or reloads creating resources disqualify 50/100 while retaining source-based 10. Ordinary numerical deviations are not basic bugs. Global failure does not invalidate other mechanics.
Correct rejection requires proof that an operation occurred and was handled correctly; unchanged state alone is insufficient. NORMAL requires processing_basis of visual_effect/explicit_feedback/event_processing/contextual_sequence. ACHIEVED requires an actual clear_target_result FRAME and all flags true; rejection requires processing_proven. trigger_mode must be permitted by the frozen standard.'''
