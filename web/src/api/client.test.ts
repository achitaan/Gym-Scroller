import { afterEach, expect, it, vi } from "vitest";
import { api, ApiError } from "./client";

const answer = (status: number, body: unknown) => ({ ok: status < 400, status, json: async () => body });

afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

it("asks a busy server again, and gives up after a while", async () => {
  vi.useFakeTimers();
  const busy = answer(503, { code: "busy", message: "Many people are sending something right now." });
  const fetch = vi.fn().mockResolvedValueOnce(busy).mockResolvedValueOnce(busy).mockResolvedValue(answer(200, [{ id: "a" }]));
  vi.stubGlobal("fetch", fetch);
  const sets = api.analyses();
  await vi.advanceTimersByTimeAsync(20_000);
  expect(await sets).toEqual([{ id: "a" }]);
  expect(fetch).toHaveBeenCalledTimes(3);

  fetch.mockReset().mockResolvedValue(busy);
  const refused = api.analyses().catch((e: unknown) => e);
  await vi.advanceTimersByTimeAsync(120_000);
  expect(await refused).toBeInstanceOf(ApiError);
  expect(fetch).toHaveBeenCalledTimes(8);
});

it("does not repeat a request that failed for another reason", async () => {
  const fetch = vi.fn().mockResolvedValue(answer(500, { code: "internal", message: "Something went wrong on our side." }));
  vi.stubGlobal("fetch", fetch);
  await expect(api.analyses()).rejects.toThrow("on our side");
  expect(fetch).toHaveBeenCalledTimes(1);
});
