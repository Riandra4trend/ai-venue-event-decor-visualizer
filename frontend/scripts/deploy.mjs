import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const FRONTEND_DIR = fileURLToPath(new URL("..", import.meta.url));
const HEALTH_FILE = fileURLToPath(
	new URL("../dist/health.json", import.meta.url),
);
const WRANGLER_ENTRY = fileURLToPath(
	new URL("../node_modules/wrangler/bin/wrangler.js", import.meta.url),
);
const VERSION_VAR = "APP_VERSION";
const DEPLOY_COMMAND = "deploy";
const VAR_FLAG = "--var";
const FILE_ENCODING = "utf8";
const MISSING_BUILD =
	"deploy: dist/health.json is missing or has no version. Run `npm run build` first.";

const readBuiltVersion = () => {
	try {
		const version = JSON.parse(
			readFileSync(HEALTH_FILE, FILE_ENCODING),
		).version;
		return typeof version === "string" && version !== "" ? version : null;
	} catch {
		return null;
	}
};

const version = readBuiltVersion();
if (version === null) {
	console.error(MISSING_BUILD);
	process.exit(1);
}

const result = spawnSync(
	process.execPath,
	[
		WRANGLER_ENTRY,
		DEPLOY_COMMAND,
		VAR_FLAG,
		`${VERSION_VAR}:${version}`,
		...process.argv.slice(2),
	],
	{ cwd: FRONTEND_DIR, stdio: "inherit" },
);
process.exit(result.status ?? 1);
