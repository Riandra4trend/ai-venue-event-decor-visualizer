import { useQuery } from "@tanstack/react-query";
import { api } from "@/api/client";
import { APP_VERSION } from "@/lib/version";
import {
	API_HEALTH_PATH,
	API_HEALTH_STATUS,
	HEALTH_QUERY_KEY,
	HEALTH_VIEW_STATUS,
	type THealthViewStatus,
} from "../constants";

export type TApiHealth = { status?: string; version?: string };

export type THealthState = {
	status: THealthViewStatus;
	webVersion: string;
	apiVersion: string | null;
	error: unknown;
	checking: boolean;
	refresh: () => void;
};

const toViewStatus = (
	pending: boolean,
	data: TApiHealth | undefined,
): THealthViewStatus => {
	if (pending) return HEALTH_VIEW_STATUS.CHECKING;
	if (data === undefined) return HEALTH_VIEW_STATUS.DOWN;
	return data.status === API_HEALTH_STATUS.OK
		? HEALTH_VIEW_STATUS.OK
		: HEALTH_VIEW_STATUS.DEGRADED;
};

export const useHealth = (): THealthState => {
	const query = useQuery({
		queryKey: HEALTH_QUERY_KEY,
		queryFn: ({ signal }): Promise<TApiHealth> =>
			api.get<TApiHealth>(API_HEALTH_PATH, { signal, auth: false }),
		retry: false,
		refetchOnWindowFocus: false,
	});

	return {
		status: toViewStatus(query.isPending, query.data),
		webVersion: APP_VERSION,
		apiVersion: query.data?.version ?? null,
		error: query.error,
		checking: query.isFetching,
		refresh: (): void => {
			void query.refetch();
		},
	};
};
