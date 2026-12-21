import { describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithClient } from "../test/renderWithClient";
import { CompetitorIntelPanel } from "./CompetitorIntelPanel";
import * as researchApi from "../api/research";
import type { CompetitorIntel } from "../types/research";

const intel: CompetitorIntel = {
  video_id: "abc", niche: "coffee_brewing", analyzed_utc: "2026-10-08T00:00:00Z",
  compared: "long-form", thumbnails_measured: 10, audience: { comments_read: 120, videos: 3 },
  videos: [{
    video_id: "v1", url: "https://www.youtube.com/watch?v=v1", title: "Roasting, explained",
    channel_title: "Bean Lab", published_utc: null, age_days: 40, duration_seconds: 540,
    views: 120000, likes: 4000, comments: 300, views_per_day: 3000, engagement_rate: 0.036,
    channel_subscribers: 20000, outlier_ratio: 6, thumbnail_url: null, thumbnail: null,
    found_by: ["relevant"],
  }],
  patterns: [{ topic: "duration", basis: "measured", statement: "Median runtime 9 min.",
               evidence_urls: ["https://www.youtube.com/watch?v=v1"] }],
  opportunities: [{ topic: "concept", basis: "inferred", statement: "Small channels break out.",
                    evidence_urls: [] }],
};

describe("CompetitorIntelPanel", () => {
  it("labels every line by its basis and leads with opportunities", async () => {
    vi.spyOn(researchApi, "getCompetitorIntel").mockResolvedValue(intel);
    renderWithClient(<CompetitorIntelPanel videoId="abc" />);
    expect(await screen.findByText("Small channels break out.")).toBeInTheDocument();
    expect(screen.getByText("Median runtime 9 min.")).toBeInTheDocument();
    expect(screen.getAllByText("measured").length).toBeGreaterThan(1);
    expect(screen.getAllByText("inferred").length).toBeGreaterThan(1);
    expect(screen.getByText("Roasting, explained").closest("a")).toHaveAttribute(
      "href", "https://www.youtube.com/watch?v=v1");
  });

  it("says why there is no analysis rather than showing nothing", async () => {
    vi.spyOn(researchApi, "getCompetitorIntel").mockResolvedValue(null);
    renderWithClient(<CompetitorIntelPanel videoId="abc" state="UNAVAILABLE" error="YOUTUBE_API_KEY is not set" />);
    expect(await screen.findByText(/did not run: YOUTUBE_API_KEY is not set/)).toBeInTheDocument();
  });
});
