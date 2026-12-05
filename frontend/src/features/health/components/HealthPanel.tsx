import type { FC, ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/cn";
import { NOT_SET } from "@/lib/format";
import {
	HEALTH_MESSAGE_KEY,
	HEALTH_NAMESPACE,
	HEALTH_VIEW_STATUS,
	type THealthViewStatus,
} from "../constants";
import type { THealthState } from "../hooks/useHealth";

const STATUS_LABEL_KEY: Readonly<Record<THealthViewStatus, string>> = {
	[HEALTH_VIEW_STATUS.CHECKING]: HEALTH_MESSAGE_KEY.STATUS_CHECKING,
	[HEALTH_VIEW_STATUS.OK]: HEALTH_MESSAGE_KEY.STATUS_OK,
	[HEALTH_VIEW_STATUS.DEGRADED]: HEALTH_MESSAGE_KEY.STATUS_DEGRADED,
	[HEALTH_VIEW_STATUS.DOWN]: HEALTH_MESSAGE_KEY.STATUS_DOWN,
};

const STATUS_CLASS: Readonly<Record<THealthViewStatus, string>> = {
	[HEALTH_VIEW_STATUS.CHECKING]: "text-fg-muted",
	[HEALTH_VIEW_STATUS.OK]: "text-success-700",
	[HEALTH_VIEW_STATUS.DEGRADED]: "text-warning-800",
	[HEALTH_VIEW_STATUS.DOWN]: "text-danger-700",
};

export const HealthPanel: FC<THealthState> = (props): ReactElement => {
	const { t } = useTranslation(HEALTH_NAMESPACE);
	return (
		<dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-3 text-sm">
			<dt className="text-fg-muted">{t(HEALTH_MESSAGE_KEY.STATUS)}</dt>
			<dd
				className={cn("font-semibold", STATUS_CLASS[props.status])}
				aria-live="polite"
			>
				{t(STATUS_LABEL_KEY[props.status])}
			</dd>
			<dt className="text-fg-muted">{t(HEALTH_MESSAGE_KEY.WEB_VERSION)}</dt>
			<dd className="font-mono text-fg">{props.webVersion}</dd>
			<dt className="text-fg-muted">{t(HEALTH_MESSAGE_KEY.API_VERSION)}</dt>
			<dd className="font-mono text-fg">{props.apiVersion ?? NOT_SET}</dd>
		</dl>
	);
};
