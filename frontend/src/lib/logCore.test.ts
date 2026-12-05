import { describe, expect, it } from "vitest";
import { ApiError } from "@/api/errors";
import {
	createLogger,
	LOG_LEVEL,
	resolveLogLevel,
	type TLogLevel,
	type TLoggerConfig,
} from "./logCore";
import { REDACTED } from "./redact";

type TCapture = { level: TLogLevel; args: readonly unknown[] };

const capture = (
	overrides: Partial<TLoggerConfig> = {},
): { lines: TCapture[]; config: TLoggerConfig } => {
	const lines: TCapture[] = [];
	const config: TLoggerConfig = {
		service: "decor-web",
		version: "1.2.3",
		environment: "production",
		level: LOG_LEVEL.INFO,
		json: true,
		now: (): number => 0,
		sink: (level, args): void => {
			lines.push({ level, args });
		},
		...overrides,
	};
	return { lines, config };
};

const parse = (line: TCapture | undefined): Record<string, unknown> =>
	JSON.parse(String(line?.args[0])) as Record<string, unknown>;

describe("resolveLogLevel", () => {
	it("honours LOG_LEVEL and defaults by environment", (): void => {
		expect(resolveLogLevel("WARN", true)).toBe(LOG_LEVEL.WARN);
		expect(resolveLogLevel(undefined, true)).toBe(LOG_LEVEL.INFO);
		expect(resolveLogLevel("verbose", false)).toBe(LOG_LEVEL.DEBUG);
	});
});

describe("createLogger", () => {
	it("writes one JSON line with the standard fields and no secrets", (): void => {
		const { lines, config } = capture();
		const logger = createLogger<"auth.failed">(config);
		const err = new ApiError({
			status: 503,
			code: "service_unavailable",
			requestId: "req-1",
			cause: new TypeError("fetch https://u:p@api.local/x?token=abc"),
		});
		logger.error("auth.failed", { err, email: "a@b.co", token: "t0k" });
		expect(lines).toHaveLength(1);
		expect(lines[0]?.level).toBe(LOG_LEVEL.ERROR);
		const record = parse(lines[0]);
		expect(record).toMatchObject({
			ts: "1970-01-01T00:00:00.000Z",
			level: "error",
			event: "auth.failed",
			service: "decor-web",
			version: "1.2.3",
			env: "production",
			requestId: "req-1",
			email: REDACTED,
			token: REDACTED,
			err: { name: "ApiError", code: "service_unavailable", status: 503 },
		});
		expect(JSON.stringify(record)).not.toContain("t0k");
		expect(JSON.stringify(record)).not.toContain("u:p@");
		expect(JSON.stringify(record)).not.toContain("token=abc");
		expect(record.err).not.toHaveProperty("stack");
	});

	it("drops lines below the configured level", (): void => {
		const { lines, config } = capture({ level: LOG_LEVEL.WARN });
		const logger = createLogger<"x">(config);
		logger.debug("x");
		logger.info("x");
		logger.warn("x");
		expect(lines.map((line) => line.level)).toEqual([LOG_LEVEL.WARN]);
	});

	it("throttles repeating events and reports how many were suppressed", (): void => {
		let clock = 0;
		const { lines, config } = capture({ now: (): number => clock });
		const logger = createLogger<"video.failed">(config);
		const options = { throttleMs: 1000 };
		logger.warn("video.failed", {}, options);
		clock = 250;
		logger.warn("video.failed", {}, options);
		clock = 500;
		logger.warn("video.failed", {}, options);
		clock = 1500;
		logger.warn("video.failed", {}, options);
		expect(lines).toHaveLength(2);
		expect(parse(lines[1]).suppressed).toBe(2);
	});

	it("prints a readable line outside production", (): void => {
		const { lines, config } = capture({ json: false, includeStack: true });
		createLogger<"route.render_failed">(config).warn("route.render_failed", {
			err: new Error("boom"),
		});
		expect(lines[0]?.args[0]).toBe("[route.render_failed]");
		expect(lines[0]?.args[1]).toMatchObject({ err: { message: "boom" } });
	});
});
