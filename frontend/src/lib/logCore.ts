import { redactText, redactValue } from "./redact";

export const LOG_LEVEL = {
	DEBUG: "debug",
	INFO: "info",
	WARN: "warn",
	ERROR: "error",
} as const;

export type TLogLevel = (typeof LOG_LEVEL)[keyof typeof LOG_LEVEL];
export type TLogFields = Readonly<Record<string, unknown>>;
export type TLogOptions = Readonly<{
	throttleMs?: number;
	throttleKey?: string;
}>;
export type TLogRecord = Record<string, unknown>;
export type TLogSink = (level: TLogLevel, args: readonly unknown[]) => void;
export type TLogWrite<TEvent extends string> = (
	event: TEvent,
	fields?: TLogFields,
	options?: TLogOptions,
) => void;
export type TLogger<TEvent extends string> = Readonly<
	Record<TLogLevel, TLogWrite<TEvent>>
>;
export type TLoggerConfig = Readonly<{
	service: string;
	version: string;
	environment: string;
	level: TLogLevel;
	json: boolean;
	includeStack?: boolean;
	sink?: TLogSink;
	now?: () => number;
}>;

type TThrottleState = { lastAt: number; suppressed: number };

const FIELD = {
	ERROR: "err",
	REQUEST_ID: "requestId",
	CODE: "code",
	STATUS: "status",
} as const;

const MAX_CAUSE_DEPTH = 2;

const LEVEL_RANK: Readonly<Record<TLogLevel, number>> = {
	[LOG_LEVEL.DEBUG]: 10,
	[LOG_LEVEL.INFO]: 20,
	[LOG_LEVEL.WARN]: 30,
	[LOG_LEVEL.ERROR]: 40,
};

const CONSOLE_SINK: Readonly<
	Record<TLogLevel, (args: readonly unknown[]) => void>
> = {
	[LOG_LEVEL.DEBUG]: (args: readonly unknown[]): void => console.debug(...args),
	[LOG_LEVEL.INFO]: (args: readonly unknown[]): void => console.info(...args),
	[LOG_LEVEL.WARN]: (args: readonly unknown[]): void => console.warn(...args),
	[LOG_LEVEL.ERROR]: (args: readonly unknown[]): void => console.error(...args),
};

const consoleSink: TLogSink = (level, args): void => CONSOLE_SINK[level](args);

const isLogLevel = (value: unknown): value is TLogLevel =>
	typeof value === "string" && Object.hasOwn(LEVEL_RANK, value);

export const resolveLogLevel = (
	configured: string | undefined,
	production: boolean,
): TLogLevel => {
	const normalized = configured?.trim().toLowerCase();
	if (isLogLevel(normalized)) return normalized;
	return production ? LOG_LEVEL.INFO : LOG_LEVEL.DEBUG;
};

const compact = (record: TLogRecord): TLogRecord =>
	Object.fromEntries(
		Object.entries(record).filter(([, value]): boolean => value !== undefined),
	);

const readField = (source: unknown, key: string): unknown =>
	source !== null && typeof source === "object"
		? (source as Record<string, unknown>)[key]
		: undefined;

const readString = (source: unknown, key: string): string | undefined => {
	const value = readField(source, key);
	return typeof value === "string" ? value : undefined;
};

export const serializeError = (
	error: unknown,
	includeStack: boolean,
	depth = 0,
): TLogRecord => {
	if (!(error instanceof Error)) return { message: redactText(String(error)) };
	const status = readField(error, FIELD.STATUS);
	const cause = depth < MAX_CAUSE_DEPTH ? error.cause : undefined;
	return compact({
		name: error.name,
		message: redactText(error.message),
		code: readString(error, FIELD.CODE),
		status: typeof status === "number" ? status : undefined,
		stack:
			includeStack && error.stack !== undefined
				? redactText(error.stack)
				: undefined,
		cause:
			cause === undefined
				? undefined
				: serializeError(cause, includeStack, depth + 1),
	});
};

const contextOf = (fields: TLogFields): TLogFields =>
	Object.fromEntries(
		Object.entries(fields).filter(
			([key]): boolean => key !== FIELD.ERROR && key !== FIELD.REQUEST_ID,
		),
	);

const requestIdOf = (fields: TLogFields): string | undefined =>
	readString(fields, FIELD.REQUEST_ID) ??
	readString(fields[FIELD.ERROR], FIELD.REQUEST_ID);

export const createLogger = <TEvent extends string>(
	config: TLoggerConfig,
): TLogger<TEvent> => {
	const sink = config.sink ?? consoleSink;
	const now = config.now ?? Date.now;
	const throttles = new Map<string, TThrottleState>();

	const admit = (key: string, windowMs: number): number | null => {
		const at = now();
		const state = throttles.get(key);
		if (state !== undefined && at - state.lastAt < windowMs) {
			state.suppressed += 1;
			return null;
		}
		throttles.set(key, { lastAt: at, suppressed: 0 });
		return state?.suppressed ?? 0;
	};

	const buildRecord = (
		level: TLogLevel,
		event: TEvent,
		fields: TLogFields,
		suppressed: number,
	): TLogRecord =>
		compact({
			...(redactValue(contextOf(fields)) as TLogRecord),
			ts: new Date(now()).toISOString(),
			level,
			event,
			service: config.service,
			version: config.version,
			env: config.environment,
			requestId: requestIdOf(fields),
			err:
				fields[FIELD.ERROR] === undefined
					? undefined
					: serializeError(fields[FIELD.ERROR], config.includeStack ?? false),
			suppressed: suppressed > 0 ? suppressed : undefined,
		});

	const write =
		(level: TLogLevel): TLogWrite<TEvent> =>
		(event, fields = {}, options = {}): void => {
			if (LEVEL_RANK[level] < LEVEL_RANK[config.level]) return;
			const suppressed =
				options.throttleMs === undefined
					? 0
					: admit(options.throttleKey ?? event, options.throttleMs);
			if (suppressed === null) return;
			const record = buildRecord(level, event, fields, suppressed);
			sink(
				level,
				config.json ? [JSON.stringify(record)] : [`[${event}]`, record],
			);
		};

	return {
		[LOG_LEVEL.DEBUG]: write(LOG_LEVEL.DEBUG),
		[LOG_LEVEL.INFO]: write(LOG_LEVEL.INFO),
		[LOG_LEVEL.WARN]: write(LOG_LEVEL.WARN),
		[LOG_LEVEL.ERROR]: write(LOG_LEVEL.ERROR),
	};
};
