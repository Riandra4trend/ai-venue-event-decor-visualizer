import { describe, expect, it } from "vitest";
import { proxyRequest } from "./proxy";
import {
	API,
	APP,
	envWith,
	readEnvelope,
	stubFetch,
	testLogger,
} from "./testing";

describe("proxyRequest", () => {
	it("answers 503 with the error envelope when no origin is configured", async (): Promise<void> => {
		const { log, lines } = testLogger();
		const request = new Request(`${APP}/api/v1/venues`, {
			headers: { "accept-language": "en" },
		});
		const response = await proxyRequest(request, envWith(), "req-1", log);
		expect(response.status).toBe(503);
		expect(response.headers.get("x-request-id")).toBe("req-1");
		expect(response.headers.get("x-robots-tag")).toBe("noindex, nofollow");
		const text = await response.text();
		expect(JSON.parse(text)).toEqual({
			error: {
				code: "service_unavailable",
				message:
					"The service is temporarily unavailable. Please try again shortly.",
				details: null,
				request_id: "req-1",
			},
		});
		expect(text).not.toContain("API_ORIGIN");
		expect(JSON.parse(lines[0] ?? "{}")).toMatchObject({
			level: "error",
			event: "proxy.origin_unset",
			requestId: "req-1",
		});
	});

	it("answers 503 and logs a redacted line when the origin is unreachable", async (): Promise<void> => {
		stubFetch((): Response => {
			throw new TypeError("connect ECONNREFUSED https://ops:pw@api.example");
		});
		const { log, lines } = testLogger();
		const request = new Request(
			`${APP}/api/v1/public/share/SECRET/scenes?share_token=abc`,
		);
		const response = await proxyRequest(request, envWith(API), "req-2", log);
		const envelope = await readEnvelope(response);
		expect(response.status).toBe(503);
		expect(envelope.error.message).toBe(
			"Layanan sedang tidak tersedia. Silakan coba lagi sebentar lagi.",
		);
		expect(envelope.error.request_id).toBe("req-2");
		const line = lines[0] ?? "";
		expect(JSON.parse(line)).toMatchObject({
			event: "proxy.origin_unreachable",
			path: "/api/v1/public/share/[redacted]/scenes",
			err: { name: "TypeError" },
		});
		expect(line).not.toContain("SECRET");
		expect(line).not.toContain("abc");
		expect(line).not.toContain("ops:pw");
	});

	it("turns a tunnel or gateway error page into the envelope", async (): Promise<void> => {
		stubFetch(
			(): Response =>
				new Response("<html>Error 1033</html>", {
					status: 530,
					headers: { "content-type": "text/html" },
				}),
		);
		const response = await proxyRequest(
			new Request(`${APP}/files/a.png`),
			envWith(API),
			"req-3",
			testLogger().log,
		);
		expect(response.status).toBe(503);
		expect((await readEnvelope(response)).error.code).toBe(
			"service_unavailable",
		);
	});

	it("passes backend error envelopes through unchanged", async (): Promise<void> => {
		const body = {
			error: { code: "provider_unavailable", message: "x", details: null },
		};
		stubFetch(
			(): Response =>
				new Response(JSON.stringify(body), {
					status: 503,
					headers: {
						"content-type": "application/json",
						"x-request-id": "srv-1",
					},
				}),
		);
		const response = await proxyRequest(
			new Request(`${APP}/api/v1/ai/run`, { method: "POST", body: "{}" }),
			envWith(API),
			"req-4",
			testLogger().log,
		);
		expect(response.status).toBe(503);
		expect(response.headers.get("x-request-id")).toBe("srv-1");
		expect(await response.json()).toEqual(body);
	});

	it("forwards the client address, request id and query to the origin", async (): Promise<void> => {
		const fetchMock = stubFetch(
			(): Response => new Response("{}", { status: 200 }),
		);
		const request = new Request(`${APP}/api/v1/venues?limit=5`, {
			headers: {
				"cf-connecting-ip": "203.0.113.7",
				"x-forwarded-for": "1.1.1.1",
				"x-real-ip": "198.51.100.9",
			},
		});
		const response = await proxyRequest(
			request,
			envWith(API),
			"req-5",
			testLogger().log,
		);
		const [url, init] = fetchMock.mock.calls[0] as [URL, RequestInit];
		const headers = new Headers(init.headers);
		expect(url.href).toBe(`${API}/api/v1/venues?limit=5`);
		expect(headers.get("x-forwarded-for")).toBe("203.0.113.7");
		expect(headers.get("x-real-ip")).toBe("203.0.113.7");
		expect(headers.get("x-forwarded-proto")).toBe("https");
		expect(headers.get("x-request-id")).toBe("req-5");
		expect(init.redirect).toBe("manual");
		expect(init.body).toBeNull();
		expect(response.headers.get("x-request-id")).toBe("req-5");
		expect(response.headers.get("x-robots-tag")).toBe("noindex, nofollow");
	});

	it("rewrites redirects that point at the API origin", async (): Promise<void> => {
		stubFetch(
			(): Response =>
				new Response(null, {
					status: 307,
					headers: { location: `${API}/api/v1/venues/` },
				}),
		);
		const response = await proxyRequest(
			new Request(`${APP}/api/v1/venues`),
			envWith(API),
			"req-6",
			testLogger().log,
		);
		expect(response.headers.get("location")).toBe(`${APP}/api/v1/venues/`);
	});

	it("returns WebSocket upgrades untouched", async (): Promise<void> => {
		const upgraded = { status: 101, headers: new Headers() } as Response;
		stubFetch((): Response => upgraded);
		const request = new Request(`${APP}/api/v1/ws/scenes/1`, {
			headers: { upgrade: "websocket" },
		});
		expect(
			await proxyRequest(request, envWith(API), "req-7", testLogger().log),
		).toBe(upgraded);
	});
});
