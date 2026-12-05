import { createLogger, resolveLogLevel, type TLogger } from "./logCore";
import { APP_VERSION } from "./version";

export const LOG_EVENT = {
	AUTH_ORG_LISTENER_FAILED: "auth.org_listener_failed",
	AUTH_TOKEN_LISTENER_FAILED: "auth.token_listener_failed",
	FEATURE_REGISTRY_INVALID: "feature_registry.invalid_routes",
	I18N_MISSING_KEY: "i18n.missing_key",
	MASK_CANVAS_INITIAL_MASK_FAILED: "mask_canvas.initial_mask_failed",
	RECOLOR_CONTEXT_RESTORE_FAILED: "recolor.context_restore_failed",
	RECOLOR_VIDEO_SAMPLE_FAILED: "recolor.video_sample_failed",
	RECOLOR_WEBGL_INIT_FAILED: "recolor.webgl_init_failed",
	ROUTE_CHUNK_LOAD_FAILED: "route.chunk_load_failed",
	ROUTE_RENDER_FAILED: "route.render_failed",
	SHARE_STATE_LISTENER_FAILED: "share.state_listener_failed",
} as const;

export type TLogEvent = (typeof LOG_EVENT)[keyof typeof LOG_EVENT];

export const LOG_THROTTLE_MS = 60_000;

const SERVICE_NAME = "decor-web";

export const logger: TLogger<TLogEvent> = createLogger<TLogEvent>({
	service: SERVICE_NAME,
	version: APP_VERSION,
	environment: import.meta.env.MODE,
	level: resolveLogLevel(import.meta.env.VITE_LOG_LEVEL, import.meta.env.PROD),
	json: import.meta.env.PROD,
	includeStack: !import.meta.env.PROD,
});
