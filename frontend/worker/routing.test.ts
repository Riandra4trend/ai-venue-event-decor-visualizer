import { describe, expect, it } from "vitest";
import worker from "./index";
import { pickLocale } from "./messages";
import { isProxyPath, resolveRequestId } from "./proxy";
import { API, APP, envWith } from "./testing";

describe("routing helpers", () => {
	it("proxies only the API and file paths", (): void => {
		expect(isProxyPath("/api/v1/venues")).toBe(true);
		expect(isProxyPath("/files/a.png")).toBe(true);
		expect(isProxyPath("/apiary")).toBe(false);
		expect(isProxyPath("/s/token")).toBe(false);
	});

	it("keeps a valid request id and replaces anything else", (): void => {
		expect(resolveRequestId("abc-123_x.y")).toBe("abc-123_x.y");
		expect(resolveRequestId("bad id\n")).toMatch(/^[0-9a-f]{32}$/);
		expect(resolveRequestId(null)).toMatch(/^[0-9a-f]{32}$/);
	});

	it("picks the response language like the backend", (): void => {
		expect(pickLocale("en-GB,en;q=0.9")).toBe("en");
		expect(pickLocale("fr, id;q=0.5")).toBe("id");
		expect(pickLocale("id;q=0.4, en;q=0.8")).toBe("en");
		expect(pickLocale("en;q=0")).toBe("id");
		expect(pickLocale(null)).toBe("id");
	});
});

describe("worker entry", () => {
	it("serves everything else from the static assets", async (): Promise<void> => {
		const env = envWith(API);
		const response = await worker.fetch(new Request(`${APP}/venues/1`), env);
		expect(await response.text()).toBe("asset");
		expect(env.ASSETS.fetch).toHaveBeenCalledTimes(1);
	});
});
