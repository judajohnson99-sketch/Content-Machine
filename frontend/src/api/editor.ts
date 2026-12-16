import { apiPost } from "./client";
import type { SceneSummary, SceneText } from "../types/assets";

// One editor change. The server validates it against the same rules the
// renderer enforces, records who made it and marks the render out of date;
// nothing here decides whether an edit is allowed.
export type StoryboardEdit =
  | { operation: "reorder"; scene_ids: string[] }
  | { operation: "set_duration"; scene_id: string; duration_seconds: number }
  | { operation: "set_trim"; scene_id: string; trim_start_seconds: number }
  | { operation: "set_text"; scene_id: string; text: SceneText | null };

export interface EditResult {
  video_id: string;
  operation: string;
  scene_id: string | null;
  timeline_seconds: number;
  scenes: SceneSummary[];
  stale_stages: string[];
}

export function editStoryboard(videoId: string, edit: StoryboardEdit): Promise<EditResult> {
  return apiPost<EditResult>(`/projects/${encodeURIComponent(videoId)}/edit/`, edit);
}
