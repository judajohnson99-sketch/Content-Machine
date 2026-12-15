import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { UploadFromDevice } from "./OwnMediaPanel";
import * as libraryApi from "../api/library";
import { ApiError } from "../api/client";

function renderIt(onUploaded = vi.fn()) {
  const queryClient = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <UploadFromDevice onUploaded={onUploaded} />
    </QueryClientProvider>,
  );
  return onUploaded;
}

afterEach(() => vi.restoreAllMocks());

describe("UploadFromDevice", () => {
  it("sends the chosen file and tells the owner the rights are still theirs to state", async () => {
    const upload = vi.spyOn(libraryApi, "uploadAsset").mockResolvedValue({ asset: {} as never, created: true });
    const onUploaded = renderIt();
    const file = new File(["x"], "IMG_1.jpg", { type: "image/jpeg" });
    await userEvent.upload(screen.getByLabelText(/choose a photo or video/i), file);
    await waitFor(() => expect(upload).toHaveBeenCalledWith(file));
    expect(await screen.findByText(/state your rights before using it/i)).toBeInTheDocument();
    expect(onUploaded).toHaveBeenCalled();
  });

  it("shows the server's refusal", async () => {
    vi.spyOn(libraryApi, "uploadAsset").mockRejectedValue(new ApiError(400, "Unsupported upload type '.exe'"));
    renderIt();
    await userEvent.upload(screen.getByLabelText(/choose a photo or video/i),
      new File(["x"], "a.exe"), { applyAccept: false });
    expect(await screen.findByRole("alert")).toHaveTextContent("Unsupported upload type");
  });
});
