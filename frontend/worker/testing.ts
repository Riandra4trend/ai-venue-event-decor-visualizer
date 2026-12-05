import { vi } from "vitest";
import { createLogger, LOG_LEVEL } from "../src/lib/logCore";
import type { TWorkerLogEvent, TWorkerLogger } from "./log";
import type { TEnv } from "./types";

export const APP = "https://decor.example";
export const API = "https://api.example";

export const testLogger = (): { log: TWorkerLogger; lines: string[] } => {
	const lines: string[] = [];
	const log = createLogger<TWorkerLogEvent>({
		service: "decor-web-proxy",
		version: "1.0.0",
		environment: "production",
		level: LOG_LEVEL.DEBUG,
		json: true,
		sink: (_level, args): void => {
			lines.push(String(args[0]));
		},
	});
	return { log, lines };
};

export const envWith = (apiOrigin?: string): TEnv => ({
	ASSETS: {
		fetch: vi.fn(async (): Promise<Response> => new Response("asset")),
	},
	API_ORIGIN: apiOrigin,
});

export const stubFetch = (
	reply: (url: URL, init: RequestInit) => Response | Promise<Response>,
): ReturnType<typeof vi.fn> => {
	const fn = vi.fn(
		async (input: URL, init: RequestInit): Promise<Response> =>
			reply(input, init),
	);
	vi.stubGlobal("fetch", fn);
	return fn;
};

export const readEnvelope = async (
	response: Response,
): Promise<{ error: Record<string, unknown> }> =>
	(await response.json()) as { error: Record<string, unknown> };
