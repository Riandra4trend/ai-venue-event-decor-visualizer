import { describe, expect, it } from "vitest";
import { REDACTED, redactPath, redactText, redactValue } from "./redact";

describe("redactText", () => {
	it("removes credentials from URLs, headers and tokens", (): void => {
		expect(redactText("postgresql://app:s3cret@db.internal:5432/decor")).toBe(
			`postgresql://${REDACTED}@db.internal:5432/decor`,
		);
		expect(redactText("GET /files/a.png?exp=1700000000&sig=abc123&dl=x")).toBe(
			`GET /files/a.png?exp=1700000000&sig=${REDACTED}&dl=x`,
		);
		expect(redactText("wss://h/api/v1/ws/s?access_token=eyJabc.def.ghi")).toBe(
			`wss://h/api/v1/ws/s?access_token=${REDACTED}`,
		);
		expect(redactText("Authorization: Bearer abc.def-123")).toBe(
			`Authorization: Bearer ${REDACTED}`,
		);
		expect(redactText("token eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl")).toBe(
			`token ${REDACTED}`,
		);
	});

	it("removes personal data and SQL parameters", (): void => {
		expect(redactText("user rina@melati.co.id failed")).toBe(
			`user ${REDACTED} failed`,
		);
		expect(redactText("call +62 812-3456-7890 or 081234567890")).toBe(
			`call ${REDACTED} or ${REDACTED}`,
		);
		expect(
			redactText("[SQL: SELECT 1] [parameters: ('rina@x.id', 'h4sh')]"),
		).toBe(`[SQL: SELECT 1] [parameters: ${REDACTED}]`);
	});

	it("keeps ordinary values readable", (): void => {
		const text = "version 0.1.0 took 0.25 s on 2026-10-12, id 9f86d081884c7d65";
		expect(redactText(text)).toBe(text);
	});
});

describe("redactPath", () => {
	it("drops query strings and masks share tokens", (): void => {
		expect(redactPath("/s/AbC123/vote?pin=1")).toBe(`/s/${REDACTED}/vote`);
		expect(redactPath("/api/v1/public/share/tok_9/scenes#x")).toBe(
			`/api/v1/public/share/${REDACTED}/scenes`,
		);
		expect(redactPath("/venues/42")).toBe("/venues/42");
	});
});

describe("redactValue", () => {
	it("masks sensitive keys at any depth", (): void => {
		expect(
			redactValue({
				password: "x",
				nested: { refreshToken: "y", apiKey: "z", note: "ok" },
				headers: { Authorization: "Bearer q", Cookie: "a=b" },
			}),
		).toEqual({
			password: REDACTED,
			nested: { refreshToken: REDACTED, apiKey: REDACTED, note: "ok" },
			headers: { Authorization: REDACTED, Cookie: REDACTED },
		});
	});

	it("serializes values JSON cannot represent", (): void => {
		expect(
			redactValue({ big: 10n, when: new Date(0), fn: (): void => {} }),
		).toEqual({ big: "10", when: "1970-01-01T00:00:00.000Z", fn: undefined });
	});
});
