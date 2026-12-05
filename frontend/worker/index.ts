import { HEADER } from "./constants";
import { workerLogger } from "./log";
import { isProxyPath, proxyRequest, resolveRequestId } from "./proxy";
import type { TEnv, TWorker } from "./types";

const handleFetch = (request: Request, env: TEnv): Promise<Response> => {
	if (!isProxyPath(new URL(request.url).pathname)) {
		return env.ASSETS.fetch(request);
	}
	const requestId = resolveRequestId(request.headers.get(HEADER.REQUEST_ID));
	return proxyRequest(request, env, requestId, workerLogger(env));
};

const worker: TWorker = { fetch: handleFetch };

export default worker;
