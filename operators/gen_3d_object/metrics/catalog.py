"""
operators/gen_3d_object/metrics/catalog.py

Row registry for this operator: measurement ids → metric keys, dimensions,
inventory roles and implementation status. The per-metric files and the
package ``__init__`` both import from here (no circular imports).
"""
from __future__ import annotations

from typing import Any

OPERATOR_NAME = "gen_3d_object"
PROTOCOL_VERSION = "gen_3d_object-metrics/1"

#: Frozen mapping measurement_id → implementation row spec.
CATALOG: dict[str, dict[str, Any]] = {
    "A2-G01": {"metric_key": "mesh.data_validity", "dimension": "DIM_COMPLETENESS", "inventory_role": "auxiliary", "implementation_status": "implemented", "calculation_type": "assertion"},
    "A2-G02": {"metric_key": "mesh.degenerate_face_ratio", "dimension": "DIM_QUALITY", "inventory_role": "auxiliary", "implementation_status": "implemented", "calculation_type": "raw_ratio"},
    "A2-G03": {"metric_key": "mesh.duplicate_face_ratio", "dimension": "DIM_QUALITY", "inventory_role": "auxiliary", "implementation_status": "implemented", "calculation_type": "raw_ratio"},
    "A2-G04": {"metric_key": "mesh.non_manifold", "dimension": "DIM_QUALITY", "inventory_role": "auxiliary", "implementation_status": "implemented", "calculation_type": "raw_ratio"},
    "A2-G05": {"metric_key": "mesh.boundary_edges", "dimension": "DIM_QUALITY", "inventory_role": "auxiliary", "implementation_status": "implemented", "calculation_type": "raw_ratio"},
    "A2-G06": {"metric_key": "mesh.self_intersection", "dimension": "DIM_QUALITY", "inventory_role": "auxiliary", "implementation_status": "implemented", "calculation_type": "raw_ratio"},
    "A2-G07": {"metric_key": "mesh.winding_normal_consistency", "dimension": "DIM_QUALITY", "inventory_role": "auxiliary", "implementation_status": "implemented", "calculation_type": "raw_ratio"},
    "A2-G08": {"metric_key": "mesh.triangle_shape_quality", "dimension": "DIM_QUALITY", "inventory_role": "auxiliary", "implementation_status": "implemented", "calculation_type": "distribution"},
    "A2-G09": {"metric_key": "mesh.connected_components", "dimension": "DIM_QUALITY", "inventory_role": "auxiliary", "implementation_status": "implemented", "calculation_type": "raw_counts"},
    "A2-G10": {"metric_key": "mesh.budget", "dimension": "DIM_PLAYABILITY", "inventory_role": "auxiliary", "implementation_status": "implemented", "calculation_type": "raw_counts_or_budget_ratio"},
    "A2-T01": {"metric_key": "texture.reference_validity", "dimension": "DIM_COMPLETENESS", "inventory_role": "core", "implementation_status": "implemented", "calculation_type": "raw_ratio"},
    "A2-T02": {"metric_key": "uv.validity_degenerate", "dimension": "DIM_QUALITY", "inventory_role": "auxiliary", "implementation_status": "implemented", "calculation_type": "raw_ratio"},
    "A2-T03": {"metric_key": "uv.overlap", "dimension": "DIM_QUALITY", "inventory_role": "auxiliary", "implementation_status": "implemented", "calculation_type": "raw_ratio"},
    "A2-T04": {"metric_key": "uv.stretch", "dimension": "DIM_QUALITY", "inventory_role": "auxiliary", "implementation_status": "implemented", "calculation_type": "distribution"},
    "A2-T05": {"metric_key": "uv.texel_density", "dimension": "DIM_QUALITY", "inventory_role": "auxiliary", "implementation_status": "implemented", "calculation_type": "distribution"},
    "A2-T06": {"metric_key": "texture.seam_consistency", "dimension": "DIM_QUALITY", "inventory_role": "auxiliary", "implementation_status": "implemented", "calculation_type": "distribution"},
    "A2-T07": {"metric_key": "material.engine_restoration", "dimension": "DIM_PLAYABILITY", "inventory_role": "core", "implementation_status": "adapter_required", "calculation_type": "assertion_table"},
    "A2-T08": {"metric_key": "appearance.image_proxy_quality", "dimension": "DIM_QUALITY", "inventory_role": "auxiliary", "implementation_status": "manual_protocol", "calculation_type": "manual_1_5_plus_adapter"},
    "A2-C01": {"metric_key": "requirement.attribute_alignment", "dimension": "DIM_COMPLETENESS", "inventory_role": "core", "implementation_status": "manual_protocol", "calculation_type": "checklist_k_over_n"},
    "A2-C02": {"metric_key": "requirement.part_completeness", "dimension": "DIM_COMPLETENESS", "inventory_role": "core", "implementation_status": "manual_protocol", "calculation_type": "checklist_k_over_n"},
    "A2-C03": {"metric_key": "asset.scale_transform", "dimension": "DIM_COMPLETENESS", "inventory_role": "core", "implementation_status": "implemented", "calculation_type": "raw_bbox_plus_target_error"},
    "A2-V01": {"metric_key": "multiview.consistency", "dimension": "DIM_QUALITY", "inventory_role": "auxiliary", "implementation_status": "manual_protocol", "calculation_type": "rater_item_matrix"},
    "A2-V02": {"metric_key": "multiview.identity_forced_choice", "dimension": "DIM_QUALITY", "inventory_role": "core", "implementation_status": "manual_protocol", "calculation_type": "forced_choice_accuracy"},
    "A2-V03": {"metric_key": "multiview.clip_semantic_proxy", "dimension": "DIM_COMPLETENESS", "inventory_role": "auxiliary", "implementation_status": "adapter_required", "calculation_type": "model_proxy_raw"},
    "A2-V04": {"metric_key": "multiview.gameplay_readability", "dimension": "DIM_GAMENESS", "inventory_role": "core", "implementation_status": "integration_only", "calculation_type": "forced_choice_accuracy"},
    "A2-V05": {"metric_key": "appearance.local_defect_review", "dimension": "DIM_QUALITY", "inventory_role": "auxiliary", "implementation_status": "manual_protocol", "calculation_type": "manual_1_5"},
    "A2-V06": {"metric_key": "multiview.reference_clip_proxy", "dimension": "DIM_COMPLETENESS", "inventory_role": "auxiliary", "implementation_status": "adapter_required", "calculation_type": "model_proxy_raw"},
    "A2-R01": {"metric_key": "rig.skeleton_compatibility", "dimension": "DIM_COMPLETENESS", "inventory_role": "conditional", "implementation_status": "implemented", "calculation_type": "assertion_table"},
    "A2-R02": {"metric_key": "rig.skinning_validity", "dimension": "DIM_COMPLETENESS", "inventory_role": "conditional", "implementation_status": "implemented", "calculation_type": "raw_ratio_by_class"},
    "A2-R03": {"metric_key": "rig.pose_stress", "dimension": "DIM_PLAYABILITY", "inventory_role": "conditional", "implementation_status": "manual_protocol", "calculation_type": "pose_assertion_k_over_n"},
    "A2-R04": {"metric_key": "rig.deformation_amplitude", "dimension": "DIM_PLAYABILITY", "inventory_role": "auxiliary", "implementation_status": "manual_protocol", "calculation_type": "distribution_import"},
    "A2-R05": {"metric_key": "rig.joint_limit_driver", "dimension": "DIM_PLAYABILITY", "inventory_role": "conditional", "implementation_status": "manual_protocol", "calculation_type": "violation_counts"},
    "A2-E01": {"metric_key": "game_readiness.importability", "dimension": "DIM_PLAYABILITY", "inventory_role": "core", "implementation_status": "adapter_required", "calculation_type": "trial_k_over_n"},
}

#: Rows that exist only as registry coverage for benchmark_tables; they never
#: fabricate an engine result. (measurement_id, metric_key, dimension, owner)
INTEGRATION_ROWS: tuple[tuple[str, str, str, str], ...] = (
    ("A2-E02", "game_readiness.runtime_usage", "DIM_PLAYABILITY", "pipeline/code_gen/playtest/eval.py"),
)

__all__ = ["OPERATOR_NAME", "PROTOCOL_VERSION", "CATALOG", "INTEGRATION_ROWS"]
