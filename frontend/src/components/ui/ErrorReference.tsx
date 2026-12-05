import type { FC, ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/cn";

const NAMESPACE = "common";
const MESSAGE_KEY = { REQUEST_ID: "errors.requestId" } as const;

type TErrorReferenceProps = { reference: string; className?: string };

export const ErrorReference: FC<TErrorReferenceProps> = (
	props,
): ReactElement => {
	const { t } = useTranslation(NAMESPACE);
	return (
		<span
			className={cn("mt-1 block font-mono text-xs opacity-80", props.className)}
		>
			{t(MESSAGE_KEY.REQUEST_ID)}: {props.reference}
		</span>
	);
};
