export const REDACTED = "[redacted]";
export const TRUNCATED = "[truncated]";

const MAX_DEPTH = 4;

const SENSITIVE_KEY =
	/authorization|cookie|password|passwd|secret|token|api[-_]?key|credential|signature|session|^sig$/i;

const SHARE_SEGMENT = /(\/(?:s|share)\/)[^/?#]+/g;
const QUERY_OR_FRAGMENT = /[?#].*$/s;

const TEXT_RULES: ReadonlyArray<readonly [RegExp, string]> = [
	[/\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+/gi, `$1 ${REDACTED}`],
	[/\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+/g, REDACTED],
	[/([a-z][a-z0-9+.-]*:\/\/)[^\s/@:]+:[^\s/@]*@/gi, `$1${REDACTED}@`],
	[
		/([?&;](?:access_token|refresh_token|share_token|voter_token|token|sig|signature|key|api_key|apikey|password|secret|code)=)[^&#\s]*/gi,
		`$1${REDACTED}`,
	],
	[/\[parameters: [^\]]*\]/gi, `[parameters: ${REDACTED}]`],
	[/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g, REDACTED],
	[
		/(?<![\w.-])(?:\+\d{1,3}|0)[\s.-]?\(?\d{2,4}\)?(?:[\s.-]?\d{3,4}){2,3}(?![\w.-])/g,
		REDACTED,
	],
];

export const redactText = (text: string): string =>
	TEXT_RULES.reduce(
		(result, [pattern, replacement]) => result.replace(pattern, replacement),
		text,
	);

export const redactPath = (path: string): string =>
	path.replace(QUERY_OR_FRAGMENT, "").replace(SHARE_SEGMENT, `$1${REDACTED}`);

export const isSensitiveKey = (key: string): boolean => SENSITIVE_KEY.test(key);

const redactEntries = (
	source: object,
	depth: number,
): Record<string, unknown> =>
	Object.fromEntries(
		Object.entries(source).map(([key, value]): [string, unknown] => [
			key,
			isSensitiveKey(key) ? REDACTED : redactValue(value, depth + 1),
		]),
	);

export const redactValue = (value: unknown, depth = 0): unknown => {
	if (typeof value === "string") return redactText(value);
	if (typeof value === "bigint") return value.toString();
	if (typeof value === "function" || typeof value === "symbol")
		return undefined;
	if (value === null || typeof value !== "object") return value;
	if (depth >= MAX_DEPTH) return TRUNCATED;
	if (value instanceof Date) return value.toISOString();
	if (value instanceof Error) {
		return { name: value.name, message: redactText(value.message) };
	}
	if (Array.isArray(value)) {
		return value.map((item: unknown): unknown => redactValue(item, depth + 1));
	}
	return redactEntries(value, depth);
};
