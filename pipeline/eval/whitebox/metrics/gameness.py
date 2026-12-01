"""Gameness: whitebox-gameness10-50-100.v4 / outcome_frame_v1.

All original layout / guidance / feedback checks of the frozen contract,
highest tier only per check:
  10  author source proves the feedback/UI/guidance is wired to gameplay
  50  triggered and observed working: correct target and core information
  100 a real frame clearly communicates the intended result to the player
Score = mean of the three group means (each 100 * mean credits).
"""
from collections import defaultdict

from ..core.llm import B
from ._formats import tiered_credit, tiered_schema

KEY = 'gameness'
NAME = 'Gameness'
FORMAT = 'tiered'
GROUPS = ('layout', 'guidance', 'feedback')
CLEAR = 'clear_intended_result'
BASIC_FLAGS = ('correct_target', 'functional_effect_proven', 'no_basic_bug',
               'correct_core_information', 'processing_proven')
RESULT_FLAGS = ('correct_target', 'no_basic_bug', 'correct_core_information',
                'recognizable_and_usable', 'intended_communication_proven')


def item_schema():
    return tiered_schema(basic_extra={'correct_core_information': B, 'processing_proven': B},
                         result_extra={'correct_core_information': B, 'recognizable_and_usable': B,
                                       'intended_communication_proven': B},
                         clear_label=CLEAR)


def credit(row, verdict):
    basic = verdict['basic_function']
    flags = BASIC_FLAGS if basic['trigger_mode'] == 'rejection' else BASIC_FLAGS[:-1]
    return tiered_credit(verdict, basic_flags=flags, result_flags=RESULT_FLAGS, clear_label=CLEAR)


def aggregate(rows, credits):
    groups = defaultdict(list)
    for r in rows:
        groups[r['group']].append(credits[r['id']])
    if set(groups) != set(GROUPS):
        raise ValueError('Gameness needs layout, guidance and feedback groups')
    return sum(100.0 * sum(v) / len(v) for v in groups.values()) / len(GROUPS)


# --- frozen per-case standard (source-only, before any runtime judge) -------
STANDARD_FIELDS = ('visible_goal', 'result_frame_description', 'correct_target_and_information',
                   'necessary_context', 'representative_basic_function')

STANDARD_PROMPT = '''Freeze the source-only Gameness v4 outcome_frame_v1 standard for ALL frozen Gameness CHECKS of this
case, using original requirements and the original author sources of ALL listed deliveries, before any runtime
judge. No runtime evidence, old scores or verdicts are supplied. Preserve criterion ids and the original
layout/guidance/feedback groups and meanings; do not turn UI/guidance/feedback checks into mechanic defeat/win
checks. Same criterion/goal across models, irrespective of implementation completeness.
Three non-additive levels: 10% real implementation wired to gameplay; 50% actually triggered, basic
feedback/UI/guidance works with correct object/core information and no known basic bug, intended result not
sufficiently established; 100% a delivered real native result frame and MINIMUM necessary context show the intended
communication works, broadly correct and recognizable so the player understands the result or next action. Broad
semantic correctness, NOT pixel similarity or full original specification. A clear single frame suffices; more
context only to resolve real ambiguity/transient effect/causality. Layout or on-screen instructions may be
automatically triggered by entering the genuine screen.
Exact timing/latency/sample count/duration/cooldown; exact coordinates/dimensions/distance/velocity; exact
numerical values; animation curves/flashing and all branches/boundaries are diagnostics ONLY at BOTH 50 and 100.
Core information must still be correct and usable: wrong object, reversed victory/defeat, key text obscured beyond
understanding or unusable controls are basic bugs. Uncovered is unknown, not a bug. Correct refusal needs the
operation handled and refused, not an unchanged screen alone. A decorative animation or success label cannot stand
in for its actual effect. Do not inherit Mechanic results. Copy original_requirement_diagnostic_only exactly from
CHECKS.requirement for traceability, not as gates. Return the exact schema, no score.'''

JUDGE_RULES = '''Gameness (tiered): award the highest supported tier per item. 10%: authored source actually integrates it into gameplay. 50%: it is triggered and basic functionality is normal, with the correct target/core information and no known basic bug, but the target outcome is not fully proven. 100%: actual native frames and minimal context clearly show that the frozen feedback/UI/guidance is broadly correct, conveys recognizable correct information and targets, and lets the player understand the result or next action. Pixel similarity, full detailed specifications, exact time/space/values, durations, animation curves, stability, and all boundaries/branches are not required. One clear frame suffices; add context only for ambiguity. Entering a screen that displays UI/instructions can count as automatic triggering. Animation/success text cannot replace the actual corresponding effect; wrong targets, wrong information, or critical occlusion cannot succeed. Missing coverage is not a bug. Correct rejection requires an actual operation to be processed. Failure/death does not erase feedback already implemented. Do not inherit mechanic-dimension conclusions.
source_existence EXISTS requires actual implementation SRC lines, not names/comments/placeholders. basic_function NORMAL requires real runtime evidence. result_outcome ACHIEVED requires actual FRAME evidence and all core correctness flags. Do not evaluate uncaptured sound/haptics; evaluate only the visual projection. trigger_mode must be permitted by the frozen standard.'''
