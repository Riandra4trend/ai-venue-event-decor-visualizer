export const PROXY_PREFIXES = ["/api/", "/files/"] as const;

export const HEADER = {
	ACCEPT_LANGUAGE: "accept-language",
	CACHE_CONTROL: "cache-control",
	CF_CONNECTING_IP: "cf-connecting-ip",
	CONTENT_TYPE: "content-type",
	CONTENT_TYPE_OPTIONS: "x-content-type-options",
	FORWARDED_FOR: "x-forwarded-for",
	FORWARDED_HOST: "x-forwarded-host",
	FORWARDED_PROTO: "x-forwarded-proto",
	HOST: "host",
	LOCATION: "location",
	REAL_IP: "x-real-ip",
	REQUEST_ID: "x-request-id",
	ROBOTS_TAG: "x-robots-tag",
	UPGRADE: "upgrade",
} as const;

export const HEADER_VALUE = {
	JSON: "application/json; charset=utf-8",
	NO_INDEX: "noindex, nofollow",
	NO_SNIFF: "nosniff",
	NO_STORE: "no-store",
	WEBSOCKET: "websocket",
} as const;

export const ERROR_CODE = {
	SERVICE_UNAVAILABLE: "service_unavailable",
} as const;

export const HTTP_STATUS = {
	SWITCHING_PROTOCOLS: 101,
	SERVICE_UNAVAILABLE: 503,
} as const;

export const HTTP_METHOD = { GET: "GET", HEAD: "HEAD" } as const;

export const ORIGIN_PROTOCOLS: ReadonlySet<string> = new Set([
	"https:",
	"http:",
]);
export const REDIRECT_MANUAL: RequestRedirect = "manual";

export const ORIGIN_DOWN_STATUSES: ReadonlySet<number> = new Set([
	502, 503, 504, 520, 521, 522, 523, 524, 525, 526, 527, 530,
]);

export const JSON_CONTENT_TYPE = /\bjson\b/i;
export const REQUEST_ID_PATTERN = /^[A-Za-z0-9._-]{1,64}$/;
export const PRODUCTION_ENV = "production";
export const DEVELOPMENT_ENV = "development";
export const NOT_SET = "-";
export const ORIGIN_ALERT_THROTTLE_MS = 10_000;
