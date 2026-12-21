import { apiDelete, apiGet, apiPost, apiPut } from "./client";
import type { AssetSourcing, DeletionPlan, PictureSourceMode, ProjectDetail, ProjectSummary, StatusReport } from "../types/project";

export function listProjects(): Promise<ProjectSummary[]> {
  return apiGet<ProjectSummary[]>("/projects/");
}

// Archived productions too - only the Studio's "Archived" view wants them.
export function listAllProjects(): Promise<ProjectSummary[]> {
  return apiGet<ProjectSummary[]>("/projects/?include_archived=1");
}

// Archiving hides a production without removing anything; restoring is the
// same call with archived=false.
export function setArchived(videoId: string, archived: boolean, reason = ""): Promise<ProjectSummary> {
  return apiPost<ProjectSummary>(`/projects/${videoId}/archive/`, { archived, reason });
}

// What deleting would remove, keep (shared concepts, library media) and
// cancel - the same plan the server then acts on.
export function getDeletionPlan(videoId: string): Promise<DeletionPlan> {
  return apiGet<DeletionPlan>(`/projects/${videoId}/deletion/`);
}

export function getSourcing(videoId: string): Promise<AssetSourcing> {
  return apiGet<AssetSourcing>(`/projects/${videoId}/sourcing/`);
}

export function setPictureSource(videoId: string, mode: PictureSourceMode): Promise<AssetSourcing> {
  return apiPut<AssetSourcing>(`/projects/${videoId}/sourcing/`, { mode });
}

export function getProject(videoId: string): Promise<ProjectDetail> {
  return apiGet<ProjectDetail>(`/projects/${videoId}/`);
}

export function getProjectStatus(videoId: string): Promise<StatusReport> {
  return apiGet<StatusReport>(`/projects/${videoId}/status/`);
}

// Permanent, with no undo: the body echoes the id being destroyed, which is
// what scripts.project.delete_project and the serializer both require.
export interface DeleteResult {
  video_id: string;
  removed: string[];
  kept?: { path: string; why: string }[];
  rescued_to_library?: string[];
  cancelled_jobs?: string[];
  actor: string;
  reason: string;
  deleted_utc: string;
}

export function deleteProject(
  videoId: string, reason = "",
): Promise<DeleteResult> {
  return apiDelete<DeleteResult>(`/projects/${videoId}/`, {
    confirm_video_id: videoId,
    reason,
  });
}
