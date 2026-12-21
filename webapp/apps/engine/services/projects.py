"""Thin adapter over scripts.project's read functions.

No business logic lives here - every function is a direct call into the
shared domain layer (see the architecture plan, §1 "final shared-domain
boundary"). This module exists only so DRF views import `apps.engine`
rather than `scripts.*` directly, keeping "who calls the CLI's code" to one
file per concern.
"""
import json

import scripts.project as project


def list_projects(include_archived=False):
    """Active projects by default; archived ones only on request.

    The domain lists everything (an archived project is still a project);
    hiding it from the operator's active view is presentation, so the
    filter lives here rather than in scripts.project.
    """
    summaries = project.list_projects()
    if include_archived:
        return summaries
    return [s for s in summaries if not s.get("archived")]


def set_archived(video_id, archived, actor, reason=""):
    """Archive or restore - scripts.project.set_archived, nothing deleted."""
    return project.set_archived(video_id, archived, actor, reason=reason)


def get_status(video_id):
    """The status_report dict, or None if the project doesn't exist."""
    return project.status_report(video_id)


def get_metadata(video_id):
    """Raw metadata.json contents, or None if the project doesn't exist."""
    pdir = project.project_dir(video_id)
    meta_path = pdir / "metadata.json"
    if not meta_path.is_file():
        return None
    return json.loads(meta_path.read_text())


def _running_stages(video_id):
    from apps.pipeline.models import PipelineRun
    return sorted(set(PipelineRun.objects.filter(
        video_id=video_id,
        status__in=[PipelineRun.STATUS_QUEUED, PipelineRun.STATUS_RUNNING],
    ).values_list("stage", flat=True)))


def _busy_refusal(video_id):
    running = _running_stages(video_id)
    if not running:
        return None
    return (f"{', '.join(running)} is still running for this production. "
            "Wait for it to finish, then delete.")


def deletion_plan(video_id):
    """scripts.project.deletion_plan, plus the one refusal only the web layer
    can see: a queued or running stage, which holds the project lock only
    between its own stages. Raises project.ProjectError for an unknown id."""
    plan = project.deletion_plan(video_id)
    busy = _busy_refusal(video_id)
    if busy:
        plan["refusals"].append(busy)
        plan["deletable"] = False
    return plan


def delete(video_id, actor, reason=""):
    """Permanently remove a production. Raises project.ProjectError."""
    busy = _busy_refusal(video_id)
    if busy:
        raise project.ProjectError([busy])
    return project.delete_project(video_id, actor, reason=reason)


def asset_sourcing(video_id):
    """scripts.project.asset_sourcing - None for an unknown project."""
    return project.asset_sourcing(video_id)


def set_picture_source(video_id, mode, actor):
    """scripts.project.set_picture_source. Raises project.ProjectError."""
    return project.set_picture_source(video_id, mode, actor)


def get_quality_report(video_id):
    """scripts.project.quality_report(): the perceptual report with its
    currency, or None when the render has not been assessed."""
    return project.quality_report(video_id)
