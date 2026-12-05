import {
	createLogger,
	resolveLogLevel,
	type TLogger,
} from "../src/lib/logCore";
import { DEVELOPMENT_ENV, NOT_SET, PRODUCTION_ENV } from "./constants";
import type { TEnv } from "./types";

export const WORKER_LOG_EVENT = {
	PROXY_ORIGIN_ERROR: "proxy.origin_error",
	PROXY_ORIGIN_UNREACHABLE: "proxy.origin_unreachable",
	PROXY_ORIGIN_UNSET: "proxy.origin_unset",
	PROXY_REQUEST: "proxy.request",
} as const;

export type TWorkerLogEvent =
	(typeof WORKER_LOG_EVENT)[keyof typeof WORKER_LOG_EVENT];

export type TWorkerLogger = TLogger<TWorkerLogEvent>;

const SERVICE_NAME = "decor-web-proxy";

let cached: TWorkerLogger | undefined;

export const createWorkerLogger = (env: TEnv): TWorkerLogger => {
	const environment = env.APP_ENV ?? DEVELOPMENT_ENV;
	const production = environment === PRODUCTION_ENV;
	return createLogger<TWorkerLogEvent>({
		service: SERVICE_NAME,
		version: env.APP_VERSION ?? NOT_SET,
		environment,
		level: resolveLogLevel(env.LOG_LEVEL, production),
		json: production,
	});
};

export const workerLogger = (env: TEnv): TWorkerLogger => {
	cached ??= createWorkerLogger(env);
	return cached;
};
