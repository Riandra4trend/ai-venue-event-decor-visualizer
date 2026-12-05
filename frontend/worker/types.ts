export type TAssetsBinding = {
	fetch: (request: Request) => Promise<Response>;
};

export type TEnv = {
	ASSETS: TAssetsBinding;
	API_ORIGIN?: string;
	APP_ENV?: string;
	APP_VERSION?: string;
	LOG_LEVEL?: string;
};

export type TWorker = {
	fetch: (request: Request, env: TEnv) => Promise<Response>;
};
