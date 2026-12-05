import { redactPath } from "../src/lib/redact";
import {
	ERROR_CODE,
	HEADER,
	HEADER_VALUE,
	HTTP_METHOD,
	HTTP_STATUS,
	JSON_CONTENT_TYPE,
	ORIGIN_ALERT_THROTTLE_MS,
	ORIGIN_DOWN_STATUSES,
	ORIGIN_PROTOCOLS,
	PROXY_PREFIXES,
	REDIRECT_MANUAL,
	REQUEST_ID_PATTERN,
} from "./constants";
import { type TWorkerLogger, WORKER_LOG_EVENT } from "./log";
import { PROXY_MESSAGE, pickLocale } from "./messages";
import type { TEnv } from "./types";

type TUpstream = { response: Response } | { error: unknown };

const ORIGIN_ALERT = { throttleMs: ORIGIN_ALERT_THROTTLE_MS } as const;

const parseUrl = (value: string): URL | null => {
	try {
		return new URL(value);
	} catch {
		return null;
	}
};

export const isProxyPath = (pathname: string): boolean =>
	PROXY_PREFIXES.some((prefix): boolean => pathname.startsWith(prefix));

export const resolveRequestId = (incoming: string | null): string =>
	incoming !== null && REQUEST_ID_PATTERN.test(incoming)
		? incoming
		: crypto.randomUUID().replaceAll("-", "");

export const parseOrigin = (value: string | undefined): URL | null => {
	const url = parseUrl(value?.trim() ?? "");
	return url !== null && ORIGIN_PROTOCOLS.has(url.protocol) ? url : null;
};

export const upstreamUrl = (request: Request, origin: URL): URL => {
	const source = new URL(request.url);
	return new URL(`${source.pathname}${source.search}`, origin.origin);
};

export const upstreamHeaders = (
	request: Request,
	requestId: string,
): Headers => {
	const source = new URL(request.url);
	const headers = new Headers(request.headers);
	const clientIp = request.headers.get(HEADER.CF_CONNECTING_IP);
	headers.delete(HEADER.HOST);
	headers.delete(HEADER.FORWARDED_FOR);
	headers.delete(HEADER.REAL_IP);
	if (clientIp !== null) {
		headers.set(HEADER.FORWARDED_FOR, clientIp);
		headers.set(HEADER.REAL_IP, clientIp);
	}
	headers.set(HEADER.FORWARDED_PROTO, source.protocol.slice(0, -1));
	headers.set(HEADER.FORWARDED_HOST, source.host);
	headers.set(HEADER.REQUEST_ID, requestId);
	return headers;
};

export const serviceUnavailable = (
	request: Request,
	requestId: string,
): Response => {
	const locale = pickLocale(request.headers.get(HEADER.ACCEPT_LANGUAGE));
	const body = {
		error: {
			code: ERROR_CODE.SERVICE_UNAVAILABLE,
			message: PROXY_MESSAGE[locale].SERVICE_UNAVAILABLE,
			details: null,
			request_id: requestId,
		},
	};
	return new Response(JSON.stringify(body), {
		status: HTTP_STATUS.SERVICE_UNAVAILABLE,
		headers: {
			[HEADER.CONTENT_TYPE]: HEADER_VALUE.JSON,
			[HEADER.CACHE_CONTROL]: HEADER_VALUE.NO_STORE,
			[HEADER.CONTENT_TYPE_OPTIONS]: HEADER_VALUE.NO_SNIFF,
			[HEADER.REQUEST_ID]: requestId,
			[HEADER.ROBOTS_TAG]: HEADER_VALUE.NO_INDEX,
		},
	});
};

const isOriginDown = (response: Response): boolean =>
	ORIGIN_DOWN_STATUSES.has(response.status) &&
	!JSON_CONTENT_TYPE.test(response.headers.get(HEADER.CONTENT_TYPE) ?? "");

const rewriteLocation = (
	location: string,
	origin: URL,
	appOrigin: string,
): string => {
	const target = parseUrl(location);
	return target !== null && target.origin === origin.origin
		? `${appOrigin}${target.pathname}${target.search}${target.hash}`
		: location;
};

const finalize = (
	upstream: Response,
	origin: URL,
	request: Request,
	requestId: string,
): Response => {
	if (upstream.status === HTTP_STATUS.SWITCHING_PROTOCOLS) return upstream;
	const response = new Response(upstream.body, upstream);
	const location = upstream.headers.get(HEADER.LOCATION);
	response.headers.set(
		HEADER.REQUEST_ID,
		upstream.headers.get(HEADER.REQUEST_ID) ?? requestId,
	);
	response.headers.set(HEADER.ROBOTS_TAG, HEADER_VALUE.NO_INDEX);
	response.headers.set(HEADER.CONTENT_TYPE_OPTIONS, HEADER_VALUE.NO_SNIFF);
	if (location !== null) {
		response.headers.set(
			HEADER.LOCATION,
			rewriteLocation(location, origin, new URL(request.url).origin),
		);
	}
	return response;
};

const fetchUpstream = (
	request: Request,
	origin: URL,
	requestId: string,
): Promise<TUpstream> => {
	const bodyless =
		request.method === HTTP_METHOD.GET || request.method === HTTP_METHOD.HEAD;
	return fetch(upstreamUrl(request, origin), {
		method: request.method,
		headers: upstreamHeaders(request, requestId),
		body: bodyless ? null : request.body,
		redirect: REDIRECT_MANUAL,
	}).then(
		(response): TUpstream => ({ response }),
		(error: unknown): TUpstream => ({ error }),
	);
};

export const proxyRequest = async (
	request: Request,
	env: TEnv,
	requestId: string,
	log: TWorkerLogger,
): Promise<Response> => {
	const context = {
		requestId,
		method: request.method,
		path: redactPath(new URL(request.url).pathname),
	};
	const origin = parseOrigin(env.API_ORIGIN);
	if (origin === null) {
		log.error(WORKER_LOG_EVENT.PROXY_ORIGIN_UNSET, context, ORIGIN_ALERT);
		return serviceUnavailable(request, requestId);
	}
	const upstream = await fetchUpstream(request, origin, requestId);
	if ("error" in upstream) {
		log.error(
			WORKER_LOG_EVENT.PROXY_ORIGIN_UNREACHABLE,
			{ ...context, err: upstream.error },
			ORIGIN_ALERT,
		);
		return serviceUnavailable(request, requestId);
	}
	if (isOriginDown(upstream.response)) {
		log.error(
			WORKER_LOG_EVENT.PROXY_ORIGIN_ERROR,
			{ ...context, status: upstream.response.status },
			ORIGIN_ALERT,
		);
		return serviceUnavailable(request, requestId);
	}
	log.debug(WORKER_LOG_EVENT.PROXY_REQUEST, {
		...context,
		status: upstream.response.status,
	});
	return finalize(upstream.response, origin, request, requestId);
};
