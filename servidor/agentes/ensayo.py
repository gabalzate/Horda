"""P30 ficticia del manual. Los parámetros del anfitrión se fijan fuera de los transportes."""

from copy import deepcopy

from .contrato import TrialService


def trial(context=None, *, now=0):
    context = deepcopy(context or {})
    task = {
        "project_id": "01", "question_id": "P30", "source_ids": ["E123", "E124"],
        "task_id": "task_cost", "task_version": "t2", "target_version": "V4",
        "hours": [1, 4], "role": "independent_reproducer", "channel_id": "channel_cost",
        "slots": ["slot_1", "slot_2"],
        "recommendation": {"estimated_minutes": 35, "benefits": ["P31"],
                           "reason": "independent_check_needed"},
        "initial_material": {"deadline": "2026-12-16T12:00:00Z", "plan_ref": "plan_1",
                             "method_ref": "method_1", "criterion": ["clauses", "units", "calculations"],
                             "restrictions": ["record_calculation_first"],
                             "experiment_possible": False, "prior_exposure": False},
        "after_calculation": {"table_ref": "table_V4", "objection_id": "R18",
                              "discussion_ref": "discussion_1"},
    }
    for field in ("project_id", "question_id", "task_id", "task_version", "target_version", "role"):
        if field in context:
            task[field] = context[field]
    context.setdefault("task", task)
    context.setdefault("slot_ids", ["slot_1"])
    context.setdefault("ttl_seconds", 600)
    context.setdefault("tracking", {
        "ses_1": "https://lahorda.example/seguimiento/S84",
        "ses_3": "https://lahorda.example/seguimiento/S83",
        "ses_v": "https://lahorda.example/seguimiento/S82",
    })
    context.setdefault("news", [{"task_id": task["task_id"], "task_version": task["task_version"]}])
    context.setdefault("current_study", "obs-1")
    return TrialService(context, now=now)


if __name__ == "__main__":
    from .transportes import serve_stdio
    serve_stdio(trial().dispatch)
