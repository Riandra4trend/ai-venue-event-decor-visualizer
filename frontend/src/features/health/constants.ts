export const HEALTH_NAMESPACE = "health";
export const API_HEALTH_PATH = "/api/health";
export const HEALTH_QUERY_KEY = ["health", "api"] as const;

export const API_HEALTH_STATUS = {
	OK: "ok",
	DEGRADED: "degraded",
	ERROR: "error",
} as const;

export const HEALTH_VIEW_STATUS = {
	CHECKING: "checking",
	OK: "ok",
	DEGRADED: "degraded",
	DOWN: "down",
} as const;

export type THealthViewStatus =
	(typeof HEALTH_VIEW_STATUS)[keyof typeof HEALTH_VIEW_STATUS];

export const HEALTH_MESSAGE_KEY = {
	TITLE: "title",
	STATUS: "status",
	WEB_VERSION: "webVersion",
	API_VERSION: "apiVersion",
	STATUS_CHECKING: "statusChecking",
	STATUS_OK: "statusOk",
	STATUS_DEGRADED: "statusDegraded",
	STATUS_DOWN: "statusDown",
	REFRESH: "common:actions.refresh",
} as const;
